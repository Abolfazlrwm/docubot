"""Build the static search walkthrough: python -m scripts.build_search_example.

The example rankings are illustrative, not the output of an embedding model.
Only the fusion scores are computed by the same function as the live API.
"""

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from apps.chat.ranking import KEYWORD_MODE, VECTOR_MODE, RetrievedChunk, fuse_rankings

ROOT = Path(__file__).resolve().parents[1]
POLICY = ROOT / "examples" / "lending-policy.txt"
OUTPUT = ROOT / "site" / "search-example.json"
DAMPING = 60


@dataclass(frozen=True)
class Example:
    question: str
    explanation: str
    evidence: int | None
    keyword: tuple[int, ...]
    vector: tuple[int, ...]


QUERIES = (
    Example(
        "LUMA4827",
        "The literal reference identifies the lending rule, not the reading room.",
        1,
        keyword=(1,),
        vector=(2, 1),
    ),
    Example(
        "How long can I keep a borrowed bike?",
        "The policy says 'bicycle' and gives a three-hour limit, even without the word 'bike'.",
        1,
        keyword=(),
        vector=(1, 2),
    ),
    Example(
        "What is the late fee?",
        "Neither passage mentions a fee. A high rank is not evidence for an amount.",
        None,
        keyword=(),
        vector=(1,),
    ),
)


def build_example() -> dict:
    title, *sections = POLICY.read_text(encoding="utf-8").strip().split("\n\n")
    passages = []
    for section in sections:
        heading, text = section.split("\n", 1)
        passages.append({"heading": heading, "text": text})

    def hits(indices: tuple[int, ...], mode: str) -> list[RetrievedChunk]:
        return [
            RetrievedChunk(
                chunk_id=i,
                document_id=1,
                document_title=title,
                chunk_index=i - 1,
                content=passages[i - 1]["text"],
                score=0.0,
                match=mode,
            )
            for i in indices
        ]

    examples = []
    for query in QUERIES:
        ranked = fuse_rankings(
            [hits(query.vector, VECTOR_MODE), hits(query.keyword, KEYWORD_MODE)],
            top_k=len(passages),
            k=DAMPING,
        )
        combined = [{"id": hit.chunk_id, "score": hit.score, "match": hit.match} for hit in ranked]
        examples.append({**asdict(query), "hybrid": combined})
    return {"document": title, "passages": passages, "queries": examples, "k": DAMPING}


def render_example() -> str:
    return json.dumps(build_example(), ensure_ascii=False, indent=2) + "\n"


if __name__ == "__main__":
    OUTPUT.write_bytes(render_example().encode("utf-8"))
