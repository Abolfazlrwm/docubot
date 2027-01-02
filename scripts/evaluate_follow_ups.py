"""Ask follow-up questions in the middle of a conversation and score the answers.

    python -m scripts.evaluate_follow_ups run dev 1/12 part-1.json
    python -m scripts.evaluate_follow_ups merge dev report.json part-*.json

Each follow-up asks the same as one of the questions in evaluation/v2, so that question
provides the label. The earlier turns hold the replies that were recorded for them.
"""

import hashlib
import json
import os
import sys
from contextlib import contextmanager
from pathlib import Path
from statistics import median
from unittest import mock

import django
from django.db import transaction

from scripts.evaluate_answers import (
    ask,
    is_correct,
    markdown,
    setup,
    shared_setup,
    summarize,
    write_report,
)
from scripts.evaluate_retrieval import LANGUAGES, index_documents
from scripts.evaluate_retrieval_v2 import DATA


def load(name: str):
    return json.loads((DATA / f"{name}.json").read_bytes())


def digest(name: str) -> str:
    return hashlib.sha256((DATA / f"{name}.json").read_bytes()).hexdigest()


def name_of(follow_up: dict) -> str:
    last = follow_up["after"][-1]
    return f"{follow_up['asks']} after {last if isinstance(last, str) else last['asks']}"


def labels_of(split: str) -> dict:
    """The key facts by follow-up. Some ask for only one fact of a longer question."""
    answers = load("answers")
    labels = {}
    for follow_up in load("follow_ups")[split]:
        label = answers.get(follow_up["asks"])
        if label and "fact" in follow_up:
            label = {"facts": [label["facts"][follow_up["fact"] - 1]]}
        if label:
            labels[name_of(follow_up)] = label
    return labels


def start_conversation(owner, turns: list, questions: dict, recorded: dict):
    from apps.chat.models import Conversation
    from apps.documents.models import Chunk

    def source(label: str) -> dict:
        # The reports name the page of a source. Its first passage is close enough.
        title, page = label.rsplit(":", 1)
        chunk = Chunk.objects.filter(document__owner=owner, document__title=title, page=page)[0]
        return {
            "document_id": chunk.document_id,
            "document_title": title,
            "chunk_index": chunk.chunk_index,
            "page": chunk.page,
        }

    conversation = Conversation.objects.create(owner=owner)
    for turn in turns:
        if isinstance(turn, str):
            turn = questions[turn] | {"asks": turn}
        row = recorded[turn["asks"]]
        conversation.messages.create(role="user", content=turn["query"])
        conversation.messages.create(
            role="assistant",
            content=row["answer"],
            sources=[source(label) for label in row["sources"]],
        )
    return conversation


@contextmanager
def rewrites_recorded():
    """Keep what the model makes of a question before the search."""
    from apps.chat import services

    original, rewrites = services.rewrite_question, []

    def rewrite(*args):
        rewrites.append(original(*args))
        return rewrites[-1]

    with mock.patch.object(services, "rewrite_question", rewrite):
        yield rewrites


def run(split: str, part: str, output: str) -> None:
    details = setup()
    corpus = load(split)
    questions = {question["id"]: question for question in corpus["questions"]}
    recorded = {row["id"]: row for row in load(f"{split}-answers")["answers"]}
    labels = labels_of(split)
    number, parts = map(int, part.split("/"))
    rows = []
    with transaction.atomic():
        owner = index_documents(
            {
                title: [page["text"] for page in document["pages"]]
                for title, document in corpus["documents"].items()
            }
        )
        for follow_up in load("follow_ups")[split][number - 1 :: parts]:
            name = name_of(follow_up)
            question = questions[follow_up["asks"]] | follow_up | {"id": name}
            conversation = start_conversation(owner, follow_up["after"], questions, recorded)
            with rewrites_recorded() as rewrites:
                row = ask(owner, question, labels.get(name, {}).get("facts", []), conversation)
            row |= {
                "after": follow_up["after"],
                "asks": follow_up["asks"],
                "new_subject": "query" not in follow_up,
                "query": question["query"],
                "rewritten": rewrites[0],
            }
            rows.append(row)
            sys.stdout.write(f"{name} {row['seconds']} s\n")
            sys.stdout.flush()
        transaction.set_rollback(True)
    Path(output).write_text(json.dumps({**details, "answers": rows}), encoding="utf-8")


def score(rows: list[dict], labels: dict) -> dict:
    """A new subject counts apart. There the conversation can only get in the way."""
    return {
        "follow_ups": summarize([row for row in rows if not row["new_subject"]], labels, []),
        "new_subjects": summarize([row for row in rows if row["new_subject"]], labels, []),
    }


def table(summary: dict) -> str:
    def counts(group: str) -> dict[str, tuple[int, int]]:
        answerable = summary["follow_ups"][group]["answerable"]
        unanswerable = summary["follow_ups"][group]["unanswerable"]
        new = summary["new_subjects"][group]
        asked = answerable["questions"]
        return {
            "Correct": (answerable["correct"], asked),
            "Correct and cites the evidence": (answerable["correct_and_cited"], asked),
            "The passages had every key fact": (answerable["facts_retrieved"], asked),
            "No answer in the pages, and it says so": (
                unanswerable["declined"],
                unanswerable["questions"],
            ),
            "New subject, correct": (new["answerable"]["correct"], new["answerable"]["questions"]),
            "In the language of the question": (
                summary["follow_ups"][group]["own_language"] + new["own_language"],
                asked + unanswerable["questions"] + new["answerable"]["questions"],
            ),
        }

    return markdown([counts(group) for group in ("all", *LANGUAGES)])


def merge(split: str, output: str, *names: str) -> None:
    parts = [json.loads(Path(name).read_bytes()) for name in names]
    answers = {row["id"]: row for part in parts for row in part.pop("answers")}
    labels = labels_of(split)
    rows = [answers[name_of(follow_up)] for follow_up in load("follow_ups")[split]]
    for row in rows:
        row["correct"] = is_correct(row, labels.get(row["id"]))
    summary = score(rows, labels)
    details = {
        "follow_ups_sha256": digest("follow_ups"),
        "labels_sha256": digest("answers"),
        "history_sha256": digest(f"{split}-answers"),
        **shared_setup(parts),
        "median_seconds": median(row["seconds"] for row in rows),
        "summary": summary,
    }
    write_report(output, details, answers=rows)
    sys.stdout.write(table(summary) + "\n")


if __name__ == "__main__":
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")
    django.setup()
    {"run": run, "merge": merge}[sys.argv[1]](*sys.argv[2:])
