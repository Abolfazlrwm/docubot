import json

import pytest

from apps.chat.ranking import MODES
from scripts.evaluate_retrieval import CORPUS, main, score_pages, summarize, validate_corpus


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
