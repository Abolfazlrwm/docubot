"""Which passages a question finds in the middle of a conversation."""

import json
from unittest.mock import Mock

import pytest
from django.db import connection
from django.urls import reverse

from apps.chat import services
from apps.chat.models import Conversation, Message
from apps.chat.retrieval import NEARBY, retrieve
from apps.chat.services import ask_question, stream_answer
from tests.factories import make_ready_document

pytestmark = pytest.mark.django_db


@pytest.fixture
def conversation(user):
    return Conversation.objects.create(owner=user)


@pytest.fixture
def fees(user):
    """More passages about fees than the model gets, so that other documents fall behind."""
    return make_ready_document(user, "Fees", [f"The fee is {n} euros." for n in range(12)])


@pytest.fixture
def bikes(user):
    passages = [f"Note {n}." for n in range(60)]
    passages[30] = "Bikes are lent for one day."
    passages[32] = "The fee is waived for members."
    passages[59] = "The fee for a lost key is high."
    return make_ready_document(user, "Bikes", passages)


def add_turn(conversation, question, answer, document, chunk_index):
    source = {"document_id": document.pk, "document_title": "", "chunk_index": chunk_index}
    conversation.messages.create(role=Message.Role.USER, content=question)
    conversation.messages.create(
        role=Message.Role.ASSISTANT, content=f"{answer} [1].", sources=[source]
    )


def places(message):
    return [(source["document_title"], source["chunk_index"]) for source in message.sources]


@pytest.mark.parametrize("streaming", [False, True])
def test_a_follow_up_looks_near_the_passage_the_last_answer_cited(
    user, conversation, fees, bikes, streaming
):
    question = "What is the fee?"
    first = ask_question(user, conversation, question, mode="keyword")
    assert {title for title, _ in places(first)} == {"Fees"}

    add_turn(conversation, "How long can I borrow a bike?", "One day", bikes, 30)
    if streaming:
        list(stream_answer(user, conversation, question, mode="keyword"))
    else:
        ask_question(user, conversation, question, mode="keyword")
    found = places(conversation.messages.last())
    assert ("Bikes", 32) in found
    assert ("Bikes", 59) not in found


def test_near_means_a_few_passages_in_the_same_document(user, fees, bikes):
    hits = retrieve(user, "fee", mode="keyword", top_k=99, near=[(bikes.pk, 59 - NEARBY)])
    assert [(hit.document_title, hit.chunk_index) for hit in hits] == [("Bikes", 32), ("Bikes", 59)]
    hits = retrieve(user, "fee", mode="keyword", top_k=99, near=[(bikes.pk, 32 - NEARBY)])
    assert [hit.chunk_index for hit in hits] == [32]


def test_a_new_subject_is_found_by_its_own_words(user, conversation, bikes):
    make_ready_document(user, "Library", ["The library opens at nine."])
    add_turn(conversation, "How long can I borrow a bike?", "One day", bikes, 30)
    answer = ask_question(user, conversation, "When does the library open?")
    assert ("Library", 0) in places(answer)


def test_a_follow_up_stays_in_the_chosen_documents(user, conversation, fees, bikes):
    add_turn(conversation, "How long can I borrow a bike?", "One day", bikes, 30)
    answer = ask_question(
        user, conversation, "What is the fee?", mode="keyword", document_ids=[fees.pk]
    )
    assert {title for title, _ in places(answer)} == {"Fees"}


def test_the_rewritten_question_is_searched_everywhere(user, conversation, bikes, monkeypatch):
    make_ready_document(user, "Manual", ["The turbine uses fuel."])
    add_turn(conversation, "How does the engine work?", "With steam", bikes, 30)
    monkeypatch.setattr(services, "rewrite_question", lambda *args: "turbine")
    answer = ask_question(user, conversation, "How much?", mode="keyword")
    assert places(answer) == [("Manual", 0)]
    assert list(conversation.messages.values_list("content", flat=True))[2] == "How much?"


def test_earlier_questions_stand_in_for_the_rewritten_one(user, conversation):
    make_ready_document(user, "Manual", ["The turbine uses fuel."])
    conversation.messages.create(role=Message.Role.USER, content="Tell me about the turbine")
    answer = ask_question(user, conversation, "How much?", mode="keyword")
    assert places(answer) == [("Manual", 0)]


def test_first_questions_are_not_rewritten(user, conversation, fees, monkeypatch):
    monkeypatch.setattr(services, "rewrite_question", Mock(side_effect=AssertionError))
    assert ask_question(user, conversation, "What is the fee?").sources


def test_sources_keep_the_score_of_their_search(user, conversation, fees, bikes):
    add_turn(conversation, "How long can I borrow a bike?", "One day", bikes, 30)
    question = "The fee is 3 euros."
    answer = ask_question(user, conversation, question, mode="vector")
    best = retrieve(user, question, mode="vector", top_k=1)[0]
    scores = {
        (source["document_title"], source["chunk_index"]): source["score"]
        for source in answer.sources
    }
    assert scores[best.document_title, best.chunk_index] == round(best.score, 4)


@pytest.fixture
def completed(conversation, bikes, monkeypatch):
    """What the model makes of the next question."""
    add_turn(conversation, "How long can I borrow a bike?", "One day", bikes, 30)
    question = "What is the fee for a bike?"
    monkeypatch.setattr(services, "rewrite_question", lambda *args: question)
    return question


def test_an_answer_says_what_was_searched_for(auth_api, conversation, completed):
    url = reverse("chat:conversation-messages", args=[conversation.pk])
    assert auth_api.post(url, {"content": "Fee?"}).data["search_query"] == completed
    history = auth_api.get(url).data["results"]
    assert [message["search_query"] for message in history] == ["", "", "", completed]


def test_a_stream_says_what_was_searched_for(user, conversation, completed):
    events = list(stream_answer(user, conversation, "Fee?"))
    for event in (events[0], events[-1]):
        assert json.loads(event.split("data: ", 1)[1])["search_query"] == completed


def test_a_first_question_is_searched_for_as_typed(user, conversation, fees):
    for question in ("What is the fee?", "zebra"):
        conversation.messages.all().delete()
        answer = ask_question(user, conversation, question, mode="keyword")
        assert answer.search_query == question


def test_an_older_release_can_still_add_messages(conversation):
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO chat_message (conversation_id, role, content, sources, model, rating,"
            " rating_comment, created_at) VALUES (%s, 'user', 'Hi', '[]', '', '', '', now())"
            " RETURNING search_query",
            [conversation.pk],
        )
        assert cursor.fetchone() == ("",)
