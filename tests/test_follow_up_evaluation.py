import json
from collections import Counter

import pytest

from scripts.evaluate_answers import is_correct, language, mentions, plain
from scripts.evaluate_follow_ups import (
    digest,
    labels_of,
    merge,
    name_of,
    run,
    score,
    start_conversation,
    table,
)
from scripts.evaluate_retrieval import index_documents
from scripts.evaluate_retrieval_v2 import DATA
from tests.test_retrieval_evaluation_v2 import load

FOLLOW_UPS = load("follow_ups")


@pytest.fixture(params=["dev", "test"])
def split(request):
    return request.param


def test_both_languages_have_the_same_mix_of_follow_ups(split):
    questions = {question["id"]: question for question in load(split)["questions"]}
    mix = Counter()
    for follow_up in FOLLOW_UPS[split]:
        question = questions[follow_up["asks"]]
        assert language(follow_up.get("query", question["query"])) == question["lang"]
        mix[question["lang"], "query" in follow_up, bool(question["evidence"])] += 1
    for lang in ("en", "fa"):
        assert mix[lang, True, True] == 24
        assert mix[lang, True, False] == mix[lang, False, True] == 4


def test_the_same_question_alone_is_answered_correctly(split):
    recorded = {row["id"]: row for row in load(f"{split}-answers")["answers"]}
    for follow_up in FOLLOW_UPS[split]:
        assert recorded[follow_up["asks"]]["correct"], name_of(follow_up)


def test_follow_ups_do_not_contain_their_answer(split):
    labels = labels_of(split)
    assert len({name_of(follow_up) for follow_up in FOLLOW_UPS[split]}) == 64
    for follow_up in FOLLOW_UPS[split]:
        label = labels.get(name_of(follow_up), {"facts": []})
        for phrases in label["facts"]:
            assert not mentions(plain(follow_up.get("query", "")), phrases), name_of(follow_up)


def test_a_follow_up_can_ask_for_one_fact_of_a_longer_question():
    whole = load("answers")["jobs-10"]["facts"]
    assert labels_of("dev")["jobs-10 after jobs-09"] == {"facts": whole[:1]}


def test_recorded_scores_belong_to_the_current_labels_and_answers(split):
    report = load(f"{split}-follow-ups")
    assert report["follow_ups_sha256"] == digest("follow_ups")
    assert report["labels_sha256"] == digest("answers")
    assert report["history_sha256"] == digest(f"{split}-answers")

    questions = {question["id"]: question for question in load(split)["questions"]}
    labels = labels_of(split)
    for row, follow_up in zip(report["answers"], FOLLOW_UPS[split], strict=True):
        question = questions[follow_up["asks"]] | follow_up
        assert row["id"] == name_of(follow_up)
        assert row["query"] == question["query"]
        assert row["pages"] == list(question["evidence"])
        assert row["correct"] is is_correct(row, labels.get(row["id"])), row["id"]
    assert score(report["answers"], labels) == report["summary"]


def test_readme_quotes_the_recorded_follow_ups(split):
    readme = (DATA / "README.md").read_text(encoding="utf-8")
    assert table(load(f"{split}-follow-ups")["summary"]) in readme


def test_main_readme_quotes_the_held_out_follow_ups():
    readme = (DATA.parents[1] / "README.md").read_text(encoding="utf-8")
    report = load("test-follow-ups")
    counts = report["summary"]["follow_ups"]["all"]["answerable"]
    assert f"[{counts['correct']} of {counts['questions']}]({report['run']})" in readme


@pytest.mark.django_db
def test_earlier_turns_hold_the_recorded_replies_and_their_sources():
    owner = index_documents({"guide": ["Return the bicycle by noon.", "Helmets are free."]})
    questions = {"guide-01": {"query": "When is the bicycle due?"}}
    recorded = {
        "guide-01": {"answer": "By noon [1].", "sources": ["guide:1"]},
        "guide-02": {"answer": "Nothing [2].", "sources": ["guide:1", "guide:2"]},
    }
    turns = ["guide-01", {"asks": "guide-02", "query": "And what does a helmet cost?"}]
    conversation = start_conversation(owner, turns, questions, recorded)
    assert [message["content"] for message in conversation.recent_messages(9)] == [
        "When is the bicycle due?",
        "By noon [1].",
        "And what does a helmet cost?",
        "Nothing [2].",
    ]
    sources = conversation.messages.last().sources
    assert [(item["document_title"], item["page"]) for item in sources] == [
        ("guide", 1),
        ("guide", 2),
    ]


@pytest.mark.django_db
def test_a_run_records_the_reply_and_what_was_searched_for(tmp_path, monkeypatch):
    monkeypatch.setattr("scripts.evaluate_follow_ups.setup", dict)
    output = tmp_path / "part.json"
    run("dev", "1/64", str(output))
    [row] = json.loads(output.read_bytes())["answers"]
    assert row["id"] == name_of(FOLLOW_UPS["dev"][0])
    assert row["answer"] and row["sources"]
    # The offline model completes nothing, so the earlier question is added.
    assert row["rewritten"].startswith(row["query"] + " Which ready-made behavior policy")


def test_parts_join_in_the_order_of_the_file(tmp_path):
    rows = [
        {
            "id": name_of(follow_up),
            "lang": "en",
            "pages": [],
            "new_subject": "query" not in follow_up,
            "facts_retrieved": False,
            "answer": "The documents do not contain the answer.",
            "cited": [],
            "seconds": 1,
        }
        for follow_up in FOLLOW_UPS["dev"]
    ]
    names = [str(tmp_path / f"part-{number}.json") for number in (1, 2)]
    for start, name in enumerate(names):
        with open(name, "w", encoding="utf-8") as part:
            json.dump({"model": "small", "answers": rows[start::2]}, part)
    output = tmp_path / "report.json"
    merge("dev", str(output), *reversed(names))
    report = json.loads(output.read_bytes())
    assert [row["id"] for row in report["answers"]] == [row["id"] for row in rows]
    declined = report["summary"]["follow_ups"]["en"]["unanswerable"]
    assert declined == {"questions": 56, "declined": 56}
    assert report["model"] == "small"
