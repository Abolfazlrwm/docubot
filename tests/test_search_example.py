"""The walkthrough runs with the production fusion code, not a second JS implementation."""

from apps.chat.ranking import RetrievedChunk, fuse_rankings
from scripts.build_search_example import DAMPING, OUTPUT, build_example, render_example


def test_checked_in_example_is_current():
    assert OUTPUT.read_text(encoding="utf-8") == render_example(), (
        "Regenerate the site data with python -m scripts.build_search_example"
    )


def test_multiple_signals_move_the_lending_rule_ahead():
    data = build_example()
    literal, semantic, missing = data["queries"]
    assert literal["question"] in data["passages"][0]["heading"]
    assert literal["vector"][0] != literal["evidence"]
    best = literal["hybrid"][0]
    assert best["id"] == literal["evidence"] == 1
    assert best["match"] == "both"
    assert best["score"] == round(1 / (DAMPING + 1) + 1 / (DAMPING + 2), 6)
    assert not semantic["keyword"] and semantic["hybrid"][0]["id"] == 1
    assert "three hours" in data["passages"][0]["text"]
    assert missing["hybrid"] and missing["evidence"] is None
    assert all("fee" not in row["text"].lower() for row in data["passages"])


def test_equal_weights_break_ties_by_id_without_mutating_source_hits():
    vector = RetrievedChunk(9, 1, "Sample", 1, "B", 0.7, page=3)
    keyword = RetrievedChunk(3, 1, "Sample", 0, "A", 0.2, match="keyword", page=2)
    for inputs in ([[vector], [keyword]], [[keyword], [vector]]):
        best = fuse_rankings(inputs, top_k=1, k=60)
        assert [(hit.chunk_id, hit.page, hit.match) for hit in best] == [(3, 2, "keyword")]
    assert vector.score == 0.7 and keyword.score == 0.2


def test_no_hits_and_zero_limit_produce_no_passages():
    assert fuse_rankings([[], []], top_k=2, k=60) == []
    hit = RetrievedChunk(1, 1, "Book", 0, "example", 1.0)
    assert fuse_rankings([[hit]], top_k=0, k=60) == []
