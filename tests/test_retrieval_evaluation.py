import json
from copy import deepcopy

import pytest

from apps.chat.ranking import HYBRID_MODE, MODES
from scripts.evaluate_retrieval import (
    BASELINE,
    CORPUS,
    RERANKED,
    check_baseline,
    check_reranking,
    main,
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


@pytest.fixture
def comparison():
    return json.loads(CORPUS.with_name("reranking.json").read_bytes())


def test_cross_encoder_report_can_be_rescored(comparison):
    modes = (*MODES, RERANKED)
    assert summarize(comparison["queries"], comparison["k"], modes) == comparison["summary"]
    check_baseline(comparison, json.loads(BASELINE.read_bytes()))
    check_reranking(comparison)


def test_reranking_cannot_drop_candidates(comparison):
    row = next(row for row in comparison["queries"] if row["ranked"][RERANKED])
    row["ranked"][RERANKED].pop()
    with pytest.raises(ValueError, match="changed the candidates"):
        check_reranking(comparison)


def test_reranking_must_beat_hybrid_overall(comparison):
    scores = comparison["summary"]["all"]["scores"]
    scores[RERANKED] = scores[HYBRID_MODE]
    with pytest.raises(ValueError, match="did not improve"):
        check_reranking(comparison)


@pytest.mark.parametrize("lang", ["en", "fa"])
def test_overall_gain_cannot_hide_a_language_regression(comparison, lang):
    scores = comparison["summary"][lang]["scores"]
    scores[RERANKED]["mrr"] = scores[HYBRID_MODE]["mrr"] / 2
    with pytest.raises(ValueError, match=f"regressed for {lang}"):
        check_reranking(comparison)
