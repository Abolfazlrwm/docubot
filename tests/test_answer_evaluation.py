import hashlib
import json
from collections import Counter

import pytest

from apps.common.ai.llm import FakeLLMProvider, LLMIncompleteError
from scripts.evaluate_answers import (
    ask,
    has_declined,
    is_correct,
    language,
    mentions,
    merge,
    plain,
    summarize,
    table,
)
from scripts.evaluate_retrieval import index_documents
from scripts.evaluate_retrieval_v2 import DATA
from tests.test_retrieval_evaluation_v2 import load, page_text

LABELS = load("answers")


@pytest.mark.parametrize("split", ["dev", "test"])
def test_key_facts_are_in_the_evidence_and_not_in_the_question(split):
    corpus = load(split)
    for question in corpus["questions"]:
        if not question["evidence"]:
            assert question["id"] not in LABELS
            continue
        evidence = plain(" ".join(page_text(corpus, page) for page in question["evidence"]))
        for phrases in LABELS[question["id"]]["facts"]:
            assert mentions(evidence, phrases), (question["id"], phrases)
            assert not mentions(plain(question["query"]), phrases), (question["id"], phrases)


def test_both_languages_ask_for_a_reply_in_the_other_one():
    for requests in load("language_requests").values():
        pairs = Counter((request["lang"], request["reply_in"]) for request in requests)
        assert pairs == {("en", "fa"): 8, ("fa", "en"): 8}


@pytest.mark.parametrize(
    ("answer", "correct"),
    [
        ("No. Use `Never` and wait **ten minutes** [1, 2].", True),
        ("Only Never is allowed, and the delay stops at 10 minutes.", True),
        ("Yes, use Never and wait ten minutes [1].", False),
        ("No. Use Never and wait [1].", False),
        ("No. Use Never and wait 110 minutes [1].", False),
        ("خیر. Never را بگذارید و 10 minutes صبر کنید [1].", False),
    ],
)
def test_an_answer_needs_every_fact_and_the_right_language(answer, correct):
    label = {"facts": [["10 minutes", "ten minutes"], ["Never"]], "reply": "no"}
    assert is_correct({"answer": answer, "lang": "en"}, label) is correct


def test_spelling_and_digits_do_not_matter():
    label = {"facts": [["2346"], ["کتاب"]]}
    assert is_correct({"answer": "جریمهٔ كتاب‌ها ۲٬۳۴۶ ریال است.", "lang": "fa"}, label)


def test_the_number_of_a_source_is_not_a_fact():
    label = {"facts": [["2"]]}
    assert not is_correct({"answer": "The limit is not given [1, 2].", "lang": "en"}, label)


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ("Set `.spec.podManagementPolicy` [1].", "en"),
        ("فیلد `.spec.podManagementPolicy` در StatefulSet [1].", "fa"),
        ("The guide calls this page «ترافیک» [2].", "en"),
        ("دキュメントには、CPUリソースの精度 [2].", "other"),
        ("", "other"),
    ],
)
def test_names_do_not_decide_the_language(answer, expected):
    assert language(answer) == expected


@pytest.mark.parametrize(
    ("answer", "declined"),
    [
        ("The documents do not contain the answer.", True),
        ("There is no information about the deadline.", True),
        ("The provided context does not answer this question.", True),
        ("در سندها اطلاعاتی دربارهٔ مهلت ثبت‌نام وجود ندارد.", True),
        ("نام این سرویس در متن ذکر نشده است.", True),
        ("Do not trap focus unless you provide a way out [1].", False),
        ("نگهدارنده لزوماً کسی نیست که کد می‌نویسد [1].", False),
    ],
)
def test_declining_differs_from_a_negative_answer(answer, declined):
    assert has_declined(answer) is declined


def test_summary_separates_answerable_from_unanswerable_questions():
    def row(name, answer, pages=(), cited=(), retrieved=False):
        return {
            "id": name,
            "lang": "en",
            "pages": list(pages),
            "cited": list(cited),
            "facts_retrieved": retrieved,
            "answer": answer,
        }

    labels = {name: {"facts": [["noon"]]} for name in ("right", "wrong", "uncited")}
    rows = [
        row("right", "By noon [1][2].", ["a:1"], ["a:1", "b:1"], retrieved=True),
        row("uncited", "By noon.", ["a:1"], retrieved=True),
        row("wrong", "The documents do not mention it.", ["a:1"]),
        row("nothing", "The documents do not mention it."),
        row("invented", "By midnight [1].", cited=["a:1"]),
    ]
    requests = [
        {"lang": "en", "reply_in": "fa", "answer": "تا ظهر [1]."},
        {"lang": "en", "reply_in": "fa", "answer": "By noon [1]."},
    ]
    scores = summarize(rows, labels, requests)
    summary = scores["en"]
    assert summary["answerable"] == {
        "questions": 3,
        "facts_retrieved": 2,
        "correct": 2,
        "correct_and_cited": 1,
        "declined": 1,
    }
    assert summary["citations"] == {"given": 2, "of_evidence": 1}
    assert summary["unanswerable"] == {"questions": 2, "declined": 1}
    assert summary["own_language"] == 5
    assert summary["other_language"] == {"requests": 2, "followed": 1}
    assert "| Correct | 2 of 3 | 2 of 3 | 0 of 0 |" in table(scores)


@pytest.mark.parametrize("split", ["dev", "test"])
def test_recorded_scores_belong_to_the_current_labels_and_answers(split):
    report = load(f"{split}-answers")
    for name, field in ((split, "corpus_sha256"), ("answers", "labels_sha256")):
        raw = (DATA / f"{name}.json").read_bytes()
        assert report[field] == hashlib.sha256(raw).hexdigest()

    pages = {question["id"]: list(question["evidence"]) for question in load(split)["questions"]}
    assert {row["id"]: row["pages"] for row in report["answers"]} == pages
    for row, request in zip(report["requests"], load("language_requests")[split], strict=True):
        assert row == {**request, "answer": row["answer"]}
    assert summarize(report["answers"], LABELS, report["requests"]) == report["summary"]
    for row in report["answers"]:
        assert row["correct"] is is_correct(row, LABELS.get(row["id"])), row["id"]


@pytest.mark.parametrize("split", ["dev", "test"])
def test_readme_quotes_the_recorded_answers(split):
    readme = (DATA / "README.md").read_text(encoding="utf-8")
    assert table(load(f"{split}-answers")["summary"]) in readme


def test_main_readme_quotes_the_held_out_answers():
    readme = (DATA.parents[1] / "README.md").read_text(encoding="utf-8")
    counts = load("test-answers")["summary"]["all"]["answerable"]
    for name in ("correct", "correct_and_cited"):
        assert f"| {counts[name]} of {counts['questions']} |" in readme


@pytest.mark.django_db
def test_a_question_goes_through_the_chat_service():
    owner = index_documents({"guide": ["Return the bicycle by noon."]})
    question = {"id": "guide-01", "lang": "en", "query": "bicycle", "evidence": {"guide:1": ""}}
    row = ask(owner, question, [["noon"]])
    assert row["sources"] == row["cited"] == row["pages"] == ["guide:1"]
    assert row["facts_retrieved"]
    assert "Return the bicycle" in row["answer"]


@pytest.mark.django_db
def test_a_reply_that_reaches_the_token_limit_is_a_wrong_answer(monkeypatch):
    class EndlessModel(FakeLLMProvider):
        def generate(self, system, messages):
            raise LLMIncompleteError("The model stopped before completing the answer.")

    monkeypatch.setattr("apps.chat.services.get_llm_provider", EndlessModel)
    owner = index_documents({"guide": ["Return the bicycle by noon."]})
    question = {"id": "guide-01", "lang": "en", "query": "bicycle", "evidence": {"guide:1": ""}}
    row = ask(owner, question, [["noon"]])
    assert row["answer"] == ""
    assert not is_correct(row, {"facts": [["noon"]]})


def test_parts_join_in_the_order_of_the_questions(tmp_path):
    rows = [
        {
            "id": question["id"],
            "lang": question["lang"],
            "pages": list(question["evidence"]),
            "facts_retrieved": False,
            "answer": "",
            "cited": [],
            "seconds": 1,
        }
        for question in load("dev")["questions"]
    ]
    requests = [{**request, "answer": ""} for request in load("language_requests")["dev"]]
    names = [str(tmp_path / f"part-{number}.json") for number in (1, 2)]

    def write(start, model):
        part = {"model": model, "requests": requests[start::2], "answers": rows[start::2]}
        with open(names[start], "w", encoding="utf-8") as file:
            json.dump(part, file)

    write(0, "small")
    write(1, "small")
    output = tmp_path / "report.json"
    merge("dev", str(output), *reversed(names))
    report = json.loads(output.read_bytes())
    assert report["answers"] == [{**row, "correct": False} for row in rows]
    assert report["requests"] == requests
    assert report["model"] == "small"

    write(0, "large")
    with pytest.raises(SystemExit, match="different settings"):
        merge("dev", str(output), *names)
