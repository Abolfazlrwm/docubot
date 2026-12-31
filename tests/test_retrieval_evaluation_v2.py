import hashlib
import json
import math
from collections import Counter
from copy import deepcopy
from urllib.parse import urlsplit

import pytest

from apps.chat.ranking import MODES
from scripts.evaluate_retrieval import RERANKED, check_baseline
from scripts.evaluate_retrieval_v2 import DATA, METRICS, latency, score, summarize


def load(name):
    return json.loads((DATA / f"{name}.json").read_bytes())


def page_text(corpus, label):
    title, number = label.split(":")
    return " ".join(corpus["documents"][title]["pages"][int(number) - 1]["text"].split())


@pytest.fixture(params=["dev", "test"])
def corpus(request):
    return load(request.param)


def test_each_relevant_page_contains_the_quoted_evidence(corpus):
    for question in corpus["questions"]:
        for label, quote in question["evidence"].items():
            assert quote in page_text(corpus, label), question["id"]


def test_near_misses_are_real_pages_that_are_not_labelled_relevant(corpus):
    for question in corpus["questions"]:
        assert page_text(corpus, question["near_miss"])
        assert question["near_miss"] not in question["evidence"], question["id"]


def test_only_questions_without_evidence_explain_what_is_missing(corpus):
    for question in corpus["questions"]:
        assert bool(question["evidence"]) != bool(question.get("unanswerable_reason"))


def test_both_languages_have_the_same_mix_of_questions(corpus):
    questions = corpus["questions"]
    mix = Counter((question["lang"], bool(question["evidence"])) for question in questions)
    assert mix == {("en", True): 52, ("en", False): 8, ("fa", True): 52, ("fa", False): 8}


def test_the_held_out_split_shares_no_article_or_question_with_dev():
    def articles(corpus):
        pages = [page for document in corpus["documents"].values() for page in document["pages"]]
        paths = [urlsplit(page["source"]).path for page in pages]
        # A translation of a dev article would give away the held-out answers.
        return {path.replace("/fa/", "/").replace("/en/", "/") for path in paths}

    dev, test = load("dev"), load("test")
    assert articles(dev).isdisjoint(articles(test))

    questions = dev["questions"] + test["questions"]
    for key in ("id", "query"):
        assert len({question[key].casefold() for question in questions}) == len(questions)


def test_a_page_scores_once_at_its_best_position():
    assert score(["a:1", "b:2"], ["c:1", "a:1", "a:1", "b:2"]) == pytest.approx(
        {
            "recall@1": 0,
            "recall@3": 1 / 2,
            "recall@5": 1,
            "mrr@5": 1 / 2,
            "ndcg@5": (1 / math.log2(3) + 1 / math.log2(5)) / (1 + 1 / math.log2(3)),
        }
    )


def test_two_relevant_pages_cannot_both_be_first():
    perfect = score(["a:1", "b:2"], ["b:2", "a:1"])
    assert perfect == {"recall@1": 1 / 2, "recall@3": 1, "recall@5": 1, "mrr@5": 1, "ndcg@5": 1}


@pytest.mark.parametrize("ranked", [[], ["b:1"], ["b:1", "b:2", "b:3", "b:4", "b:5", "a:1"]])
def test_a_page_outside_the_first_five_scores_zero(ranked):
    assert set(score(["a:1"], ranked).values()) == {0}


def test_unanswerable_questions_are_counted_but_not_scored():
    def row(lang, pages, ranked):
        return {"lang": lang, "pages": pages, "near_miss": "a:9", "ranked": {"vector": ranked}}

    answerable = [row("en", ["a:1"], ["a:9", "a:1"]), row("fa", ["b:1"], ["b:1", "a:9"])]
    unanswerable = [row("en", [], ["a:9"]), row("fa", [], [])]
    summary = summarize(answerable + unanswerable, ("vector",))

    assert summary["all"]["queries"] == 2
    assert summary["all"]["scores"]["vector"]["mrr@5"] == 3 / 4
    assert summary["en"]["near_miss_first"] == {"vector": 1}
    assert summary["fa"]["near_miss_first"] == {"vector": 0}
    assert summary["all"]["no_hits"] == {"vector": 0}
    assert summary["all"]["unanswerable"] == {"queries": 2, "no_hits": {"vector": 1}}


def test_latency_leaves_out_the_question_that_loads_the_models():
    rows = [{"seconds": {"reranking": seconds}} for seconds in (9.0, *[0.05] * 30)]
    assert latency(rows) == {"reranking": {"p50": 50, "p95": 50}}


@pytest.mark.parametrize("split", ["dev", "test"])
def test_recorded_scores_belong_to_the_current_labels_and_rankings(split):
    report = load(f"{split}-results")
    corpus = (DATA / f"{split}.json").read_bytes()
    assert report["corpus_sha256"] == hashlib.sha256(corpus).hexdigest()

    labels = {question["id"]: list(question["evidence"]) for question in load(split)["questions"]}
    assert {row["id"]: row["pages"] for row in report["queries"]} == labels
    assert summarize(report["queries"], (*MODES, RERANKED)) == report["summary"]


@pytest.mark.parametrize("metric", METRICS)
def test_a_drop_in_one_language_fails_the_dev_check(metric):
    recorded = load("dev-results")
    report = deepcopy(recorded)
    report["summary"]["fa"]["scores"]["vector"][metric] -= 0.0001
    with pytest.raises(ValueError, match=f"fa/vector/{metric}"):
        check_baseline(report, recorded, METRICS)


def test_readme_quotes_the_recorded_held_out_scores():
    readme = (DATA.parents[1] / "README.md").read_text(encoding="utf-8")
    for mode, scores in load("test-results")["summary"]["all"]["scores"].items():
        row = " | ".join(f"{scores[metric]:.4f}" for metric in METRICS)
        assert f"| {row} |" in readme, mode
