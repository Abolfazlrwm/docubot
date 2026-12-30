import json
from copy import deepcopy
from unittest.mock import Mock

import pytest

from apps.chat.ranking import MODES, RetrievedChunk
from scripts.evaluate_retrieval import (
    BASELINE,
    CORPUS,
    check_baseline,
    main,
    rerank,
    score_pages,
    summarize,
    validate_corpus,
)


def test_all_labels_resolve_to_a_document_page():
    validate_corpus(**json.loads(CORPUS.read_bytes()))


@pytest.mark.parametrize("labels", [[], ["a:2"], ["b:1"], ["a:1", "a:1"]])
def test_missing_and_duplicate_labels_are_rejected(labels):
    questions = [
        {"lang": "en", "query": "Where?", "pages": labels},
        {"lang": "fa", "query": "کجا؟", "pages": ["a:1"]},
    ]
    with pytest.raises(ValueError, match="Invalid relevant pages"):
        validate_corpus({"a": ["One page"]}, questions)


def test_cannot_drop_a_language_or_count_the_same_query_twice():
    en = {"lang": "en", "query": "Where?", "pages": ["a:1"]}
    fa = {"lang": "fa", "query": "کجا؟", "pages": ["a:1"]}
    with pytest.raises(ValueError, match="English and Persian"):
        validate_corpus({"a": ["One page"]}, [en])
    with pytest.raises(ValueError, match="repeated query"):
        validate_corpus({"a": ["One page"]}, [en, fa, {**en, "query": " where? "}])


def test_page_recall_and_reciprocal_rank_use_original_chunk_positions():
    expected = ["a:2", "b:1"]
    ranked = ["a:1", "a:1", "a:2", "a:2", "b:1"]
    assert score_pages(expected, ranked, 2) == (0, 0)
    assert score_pages(expected, ranked, 4) == (1 / 2, 1 / 3)
    assert score_pages(expected, ranked, 5) == (1, 1 / 3)
    assert score_pages(expected, [], 5) == (0, 0)


def test_average_weights_queries_equally_and_includes_misses():
    def row(lang, pages, results):
        return {"lang": lang, "pages": pages, "ranked": dict.fromkeys(MODES, results)}

    rows = [
        row("fa", ["a:1", "a:2"], ["a:1"]),
        row("en", ["a:1"], []),
        row("en", ["b:1"], ["a:1", "b:1"]),
    ]
    summary = summarize(rows, 5)
    assert summary["all"]["queries"] == len(rows)
    for mode in MODES:
        assert summary["all"]["scores"][mode] == {"recall": 1 / 2, "mrr": 1 / 2}
        assert summary["fa"]["scores"][mode] == {"recall": 1 / 2, "mrr": 1}
        assert summary["en"]["scores"][mode] == {"recall": 1 / 2, "mrr": 1 / 4}


@pytest.mark.parametrize(("actions", "provider"), [("true", "fake"), ("false", "local")])
def test_evaluation_requires_ci_and_real_embeddings(monkeypatch, settings, actions, provider):
    monkeypatch.setenv("GITHUB_ACTIONS", actions)
    settings.EMBEDDING_PROVIDER = provider
    with pytest.raises(SystemExit, match="requires FastEmbed on GitHub Actions"):
        main()


def test_recorded_scores_can_be_reproduced_from_the_rankings():
    baseline = json.loads(BASELINE.read_bytes())
    rows = baseline["queries"]
    for row in rows:
        assert set(row["ranked"]) == set(MODES)
        assert all(len(ranks) <= baseline["k"] for ranks in row["ranked"].values())
    assert summarize(rows, baseline["k"]) == baseline["summary"]
    check_baseline(baseline, baseline)


def test_gate_checks_the_actual_page_labels_too():
    baseline = json.loads(BASELINE.read_bytes())
    report = deepcopy(baseline)
    report["queries"][0]["pages"] = ["other:2"]
    with pytest.raises(ValueError, match="page labels differ"):
        check_baseline(report, baseline)


@pytest.mark.parametrize("metric", ["recall", "mrr"])
def test_language_regression_fails_even_when_the_overall_score_is_unchanged(metric):
    baseline = json.loads(BASELINE.read_bytes())
    report = deepcopy(baseline)
    report["summary"]["fa"]["scores"]["vector"][metric] -= 1 / len(report["queries"])
    with pytest.raises(ValueError, match=f"fa/vector/{metric}"):
        check_baseline(report, baseline)


@pytest.mark.parametrize("key", ["corpus_sha256", "k", "model"])
def test_gate_rejects_incomparable_runs(key):
    baseline = json.loads(BASELINE.read_bytes())
    with pytest.raises(ValueError, match=key):
        check_baseline({**baseline, key: None}, baseline)


def test_reranking_keeps_the_same_candidates_and_breaks_ties_by_fusion_order():
    hits = [RetrievedChunk(i, i, "book", 0, f"Part {i}", 0.1) for i in range(3)]
    encoder = Mock()
    encoder.rerank.return_value = iter([-1.0, 1.0, 1.0])
    assert rerank("Where?", hits, encoder) == [hits[1], hits[2], hits[0]]
    encoder.rerank.assert_called_once_with("Where?", [hit.content for hit in hits], batch_size=4)


@pytest.mark.parametrize("scores", [[1], [1, 2, 3], [1, float("nan")], [float("inf"), 1]])
def test_missing_or_invalid_scores_cannot_enter_the_comparison(scores):
    hits = [RetrievedChunk(i, i, "book", 0, f"Part {i}", 0.1) for i in range(2)]
    encoder = Mock()
    encoder.rerank.return_value = scores
    with pytest.raises(ValueError):
        rerank("Where?", hits, encoder)
