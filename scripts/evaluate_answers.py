"""Ask the chat the questions in evaluation/v2 and score its answers.

    python -m scripts.evaluate_answers run dev 1/12 part-1.json
    python -m scripts.evaluate_answers merge dev report.json part-*.json

The model is whatever LLM_PROVIDER points at. No model judges the answers. They are
compared with the key facts in evaluation/v2/answers.json. Each split also has requests
for a reply in the other language, where only the language counts.
"""

import hashlib
import json
import os
import platform
import re
import sys
import time
from pathlib import Path
from statistics import median

import django
from django.conf import settings
from django.db import transaction

from apps.documents.spelling import fold_spelling
from scripts.evaluate_retrieval import LANGUAGES, index_documents
from scripts.evaluate_retrieval_v2 import DATA

OPENINGS = {"yes": "yes", "بله": "yes", "بلی": "yes", "no": "no", "خیر": "no", "نه": "no"}
_MARKERS = re.compile(r"\[\d{1,3}(?:\s*[,،]\s*\d{1,3})*\]")
_DECLINED = re.compile(
    r"\b(?:do|does|did)(?:n't| not) "
    r"(?:answer|contain|provide|mention|specify|include|state|give|say|name)"
    r"|\bno (?:information|mention|details?|specific|explicit|indication)\b"
    r"|\bnot (?:contained|provided|mentioned|specified|stated|included|available|given|sufficient)"
    r"|\binsufficient|\b(?:cannot|can't|could not|unable to) (?:be )?(?:answer|determine|find)"
    r"|(?:وجود|ذکر|اشاره|اشاره ای|ارائه|مشخص|بیان|گفته|داده|قید|تعیین|یافت) (?:ندار|نشد|نکرد)"
    r"|(?:شامل|حاوی|اطلاعات|پاسخ|توضیح|جزئیات)[^.]{0,160}(?:نیست|نمی شو|نمی باش|ندار|نیامده)"
)


def plain(text: str) -> str:
    """Drop the differences between two correct ways to write the same thing."""
    text = fold_spelling(text).casefold().replace("\N{RIGHT SINGLE QUOTATION MARK}", "'")
    text = text.replace("\N{ARABIC DECIMAL SEPARATOR}", ".")
    text = re.sub(r"[*`]|(?<=\d)[,٬](?=\d{3})", "", text)
    return " ".join(text.split())


def mentions(text: str, phrases: list[str]) -> bool:
    """Whether one of the phrases starts at a word of the plain text. 24 is not 240."""
    for phrase in map(plain, phrases):
        end = r"(?!\d)" if phrase[-1].isdigit() else ""
        if re.search(rf"(?<!\w){re.escape(phrase)}{end}", text):
            return True
    return False


def language(answer: str) -> str:
    """Count words, not letters: Persian answers are full of names such as `.spec.template`."""
    words = answer.split()
    if not words or re.search(r"[^\W\d_A-Za-z\u00c0-\u024f\u0600-\u06ff]", answer):
        return "other"
    persian = sum(bool(re.search("[\u0600-\u06ff]", word)) for word in words)
    latin = sum(bool(re.fullmatch(r"\W*[A-Za-z]+\W*", word)) for word in words)
    return "fa" if persian >= latin and persian else "en"


def is_correct(row: dict, label: dict | None) -> bool:
    """Whether the reader gets every key fact, in the language of the question.

    Without a label the pages have no answer, and the reply has to say so.
    """
    if label is None:
        return has_declined(row["answer"])
    text = plain(_MARKERS.sub(" ", row["answer"]))
    opening = re.match(r"\W*(\w+)", text)
    said = OPENINGS.get(opening[1]) if opening else None
    if said and said != label.get("reply", said):
        return False
    return language(row["answer"]) == row["lang"] and all(
        mentions(text, phrases) for phrases in label["facts"]
    )


def has_declined(answer: str) -> bool:
    return bool(_DECLINED.search(plain(answer)))


def summarize(rows: list[dict], labels: dict, requests: list[dict]) -> dict:
    summary = {}
    for group in ("all", *LANGUAGES):
        subset = [row for row in rows if group in ("all", row["lang"])]
        translated = [row for row in requests if group in ("all", row["lang"])]
        answerable = [row for row in subset if row["pages"]]
        correct = [row for row in answerable if is_correct(row, labels[row["id"]])]
        cited = [(page, row["pages"]) for row in answerable for page in row["cited"]]
        summary[group] = {
            "answerable": {
                "questions": len(answerable),
                "facts_retrieved": sum(row["facts_retrieved"] for row in answerable),
                "correct": len(correct),
                "correct_and_cited": sum(
                    not set(row["pages"]).isdisjoint(row["cited"]) for row in correct
                ),
                "declined": sum(
                    has_declined(row["answer"]) for row in answerable if row not in correct
                ),
            },
            "citations": {
                "given": len(cited),
                "of_evidence": sum(page in pages for page, pages in cited),
            },
            "unanswerable": {
                "questions": len(subset) - len(answerable),
                "declined": sum(has_declined(row["answer"]) for row in subset if not row["pages"]),
            },
            "own_language": sum(language(row["answer"]) == row["lang"] for row in subset),
            "other_language": {
                "requests": len(translated),
                "followed": sum(language(row["answer"]) == row["reply_in"] for row in translated),
            },
        }
    return summary


def table(summary: dict) -> str:
    """The summary for people, as in the README."""

    def counts(group: str) -> dict[str, tuple[int, int]]:
        answerable, citations = summary[group]["answerable"], summary[group]["citations"]
        unanswerable, other = summary[group]["unanswerable"], summary[group]["other_language"]
        asked = answerable["questions"]
        return {
            "Correct": (answerable["correct"], asked),
            "Correct and cites the evidence": (answerable["correct_and_cited"], asked),
            "The passages had every key fact": (answerable["facts_retrieved"], asked),
            "Citations that lead to the evidence": (citations["of_evidence"], citations["given"]),
            "No answer in the pages, and it says so": (
                unanswerable["declined"],
                unanswerable["questions"],
            ),
            "In the language of the question": (
                summary[group]["own_language"],
                asked + unanswerable["questions"],
            ),
            "In the other language when asked to": (other["followed"], other["requests"]),
        }

    return markdown([counts(group) for group in ("all", *LANGUAGES)])


def markdown(columns: list[dict[str, tuple[int, int]]]) -> str:
    lines = ["| | All | English | Persian |", "| --- | ---: | ---: | ---: |"]
    for name in columns[0]:
        cells = " | ".join("{} of {}".format(*column[name]) for column in columns)
        lines.append(f"| {name} | {cells} |")
    return "\n".join(lines)


def reply(owner, query: str, conversation=None):
    """Ask in a new conversation, unless the question continues one."""
    from apps.chat.models import Conversation, Message
    from apps.chat.services import ask_question
    from apps.common.ai.llm import LLMIncompleteError

    conversation = conversation or Conversation.objects.create(owner=owner)
    try:
        return ask_question(owner, conversation, query)
    except LLMIncompleteError:
        return Message()  # Empty, so it counts as a wrong answer.


def ask(owner, question: dict, facts: list[list[str]], conversation=None) -> dict:
    from apps.chat.services import extract_citations
    from apps.documents.models import Chunk

    started = time.monotonic()
    message = reply(owner, question["query"], conversation)
    seconds = round(time.monotonic() - started, 1)
    pages = [f"{source['document_title']}:{source['page']}" for source in message.sources]
    # A message keeps only the start of each passage.
    passages = [
        Chunk.objects.get(document=source["document_id"], chunk_index=source["chunk_index"]).content
        for source, page in zip(message.sources, pages, strict=True)
        if page in question["evidence"]
    ]
    evidence = plain(" ".join(passages))
    citations = extract_citations(message.content, message.sources)
    return {
        "id": question["id"],
        "lang": question["lang"],
        "pages": list(question["evidence"]),
        "sources": pages,
        "facts_retrieved": bool(facts) and all(mentions(evidence, phrases) for phrases in facts),
        "answer": message.content,
        "cited": [pages[citation["number"] - 1] for citation in citations],
        "seconds": seconds,
        "tokens": [message.prompt_tokens, message.completion_tokens],
    }


def setup() -> dict:
    """What the answers depend on besides the code."""
    if settings.EMBEDDING_PROVIDER == "fake" or settings.LLM_PROVIDER == "fake":
        raise SystemExit("Answers need real embeddings and a real language model.")
    return {
        "model": settings.LLM_MODEL,
        "machine": platform.machine(),
        "chunk_size": settings.CHUNK_SIZE,
        "reranked": settings.CHAT_RERANK_ENABLED,
        "passages": (
            settings.RETRIEVAL_TOP_K if settings.CHAT_RERANK_ENABLED else settings.CHAT_TOP_K
        ),
    }


def run(split: str, part: str, output: str) -> None:
    details = setup()
    corpus = json.loads((DATA / f"{split}.json").read_bytes())
    labels = json.loads((DATA / "answers.json").read_bytes())
    requests = json.loads((DATA / "language_requests.json").read_bytes())[split]
    number, parts = map(int, part.split("/"))
    rows = []
    with transaction.atomic():
        owner = index_documents(
            {
                title: [page["text"] for page in document["pages"]]
                for title, document in corpus["documents"].items()
            }
        )
        for question in corpus["questions"][number - 1 :: parts]:
            row = ask(owner, question, labels.get(question["id"], {}).get("facts", []))
            rows.append(row)
            sys.stdout.write(f"{row['id']} {row['seconds']} s\n")
            sys.stdout.flush()
        translated = [
            {**request, "answer": reply(owner, request["query"]).content}
            for request in requests[number - 1 :: parts]
        ]
        transaction.set_rollback(True)
    report = {**details, "requests": translated, "answers": rows}
    Path(output).write_text(json.dumps(report), encoding="utf-8")


def merge(split: str, output: str, *names: str) -> None:
    raw = (DATA / f"{split}.json").read_bytes()
    raw_labels = (DATA / "answers.json").read_bytes()
    parts = [json.loads(Path(name).read_bytes()) for name in names]
    answers = {row["id"]: row for part in parts for row in part.pop("answers")}
    replies = {row["query"]: row for part in parts for row in part.pop("requests")}
    labels = json.loads(raw_labels)
    rows = [answers[question["id"]] for question in json.loads(raw)["questions"]]
    for row in rows:
        row["correct"] = is_correct(row, labels.get(row["id"]))
    requests = json.loads((DATA / "language_requests.json").read_bytes())[split]
    translated = [replies[request["query"]] for request in requests]
    summary = summarize(rows, labels, translated)
    details = {
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "labels_sha256": hashlib.sha256(raw_labels).hexdigest(),
        **shared_setup(parts),
        "median_seconds": median(row["seconds"] for row in rows),
        "summary": summary,
    }
    write_report(output, details, requests=translated, answers=rows)
    sys.stdout.write(table(summary) + "\n")


def shared_setup(parts: list[dict]) -> dict:
    """What is left of the parts without their answers has to be the same."""
    if any(part != parts[0] for part in parts):
        raise SystemExit("The parts were made with different settings.")
    return parts[0]


def write_report(output: str, details: dict, **lists: list[dict]) -> None:
    address = "{GITHUB_SERVER_URL}/{GITHUB_REPOSITORY}/actions/runs/{GITHUB_RUN_ID}"
    report = {
        "run": address.format_map(os.environ) if "GITHUB_RUN_ID" in os.environ else None,
        "commit": os.environ.get("GITHUB_SHA"),
        **details,
        **{name: [] for name in lists},
    }
    text = json.dumps(report, indent=2)
    # One line per question keeps the diffs readable.
    for name, items in lists.items():
        lines = ",\n".join("    " + json.dumps(item, ensure_ascii=False) for item in items)
        text = text.replace(f'"{name}": []', f'"{name}": [\n{lines}\n  ]')
    Path(output).write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")
    django.setup()
    {"run": run, "merge": merge}[sys.argv[1]](*sys.argv[2:])
