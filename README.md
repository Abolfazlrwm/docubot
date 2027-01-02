# DocuBot

Search PDF, DOCX, Markdown and plain text documents. Ask a question through
the Django REST API and get JSON or a stream of server-sent events. A citation
such as `[1]` points to a passage and its source page.

[![CI](https://github.com/Abolfazlrwm/docubot/actions/workflows/ci.yml/badge.svg)](https://github.com/Abolfazlrwm/docubot/actions/workflows/ci.yml)
[![Coverage](https://codecov.io/gh/Abolfazlrwm/docubot/graph/badge.svg)](https://codecov.io/gh/Abolfazlrwm/docubot)

[Read its answers](https://abolfazlrwm.github.io/docubot/#answers) ·
[Try the ranking walkthrough](https://abolfazlrwm.github.io/docubot/#walkthrough) ·
[API reference](docs/API.md) · [Architecture](docs/ARCHITECTURE.md) ·
[Changelog](CHANGELOG.md)

## Retrieval evaluation

The test set asks 120 held-out questions, half in English and half in Persian,
over 73 pages of the Open Source Guides and the Kubernetes docs. The
[latest run](https://github.com/Abolfazlrwm/docubot/actions/runs/52965030439)
used multilingual MiniLM and the default settings. Scores average the 104
questions that have an answer:

| Mode | Recall@1 | Recall@3 | Recall@5 | MRR@5 | nDCG@5 |
| --- | ---: | ---: | ---: | ---: | ---: |
| `vector` | 0.6490 | 0.8750 | 0.8846 | 0.7949 | 0.8075 |
| `keyword` | 0.5865 | 0.6971 | 0.7019 | 0.6859 | 0.6721 |
| `hybrid` | 0.6538 | 0.8606 | 0.9519 | 0.8112 | 0.8402 |
| `hybrid`, reranked | 0.8510 | 0.9519 | 0.9808 | 0.9442 | 0.9508 |

Passages have at most 550 characters, about as much as the embedding model
reads. Keyword search looks for at least 25% of the question's content words and
ignores Persian spelling variants. In the
[first run](https://github.com/Abolfazlrwm/docubot/actions/runs/52831993865) on
the same questions, passages were longer and keyword search required every word.
Hybrid then had a Recall@5 of 0.7740 and an MRR@5 of 0.6771. The new limits were
chosen on a [separate set](evaluation/v2/dev.json).

Hybrid is the default for search and chat. It also finds exact codes such as
`LUMA4827` that vector search [missed](evaluation/baseline.json). Request
`"mode":"vector"` if you rely on cosine scores.

The last row scores ten hybrid hits with a cross-encoder and keeps the best
five. It moved the first correct page up for 26 questions and down for 3. It
took a median of 1.5 seconds per question, against 20 milliseconds for the
hybrid search, and each web process needs about 1 GB more memory. That is why
[chat reranking](docs/ARCHITECTURE.md#optional-chat-reranking) is off by default.

The other 16 questions have no answer in these pages. Vector and hybrid search
returned passages for all of them, so a hit is not proof that an answer exists.

One annotator labelled the questions and nobody else has reviewed them. See the
[labels, scoring and limits](evaluation/v2/README.md). CI checks the separate
set and the original [32 questions](evaluation/corpus.json) about short
fictional pages for regressions.

## Answer evaluation

In CI, an open model (Gemma 4 12B) answers the same questions through the chat service.
An answer is correct if it has every key fact and is in the language of the question. No
second model judges it. For the held-out questions:

| | [1.8.0](https://github.com/Abolfazlrwm/docubot/actions/runs/53060577299) | [1.9.0](https://github.com/Abolfazlrwm/docubot/actions/runs/53092765410) |
| --- | ---: | ---: |
| Correct | 94 of 104 | 102 of 104 |
| Correct and cites the right page | 87 of 104 | 101 of 104 |
| Says so if the pages have no answer | 15 of 16 | 16 of 16 |
| In the language of the question | 118 of 120 | 120 of 120 |

The model now gets ten passages instead of five and a clearer prompt, both chosen on the
dev questions. For the two wrong answers, search did not find the passage. Three others
are less clear than they should be.

A follow-up such as "And if I set it to zero?" only makes sense after the question
before it. Chat answers
[42 of 48](https://github.com/Abolfazlrwm/docubot/actions/runs/53258599285)
held-out follow-ups correctly, or
[44](https://github.com/Abolfazlrwm/docubot/actions/runs/53258624140)
with reranking. In release 1.9.0 it was
[38](https://github.com/Abolfazlrwm/docubot/actions/runs/53258397938).

[Read every reply](https://abolfazlrwm.github.io/docubot/#answers) next to its
sources, or see [what changed and how they are scored](evaluation/v2/README.md#answers).

## Quickstart

```bash
git clone --filter=blob:none https://github.com/Abolfazlrwm/docubot.git
cd docubot
cp .env.example .env
```

For a demo without model downloads, set `EMBEDDING_PROVIDER=fake` in `.env`.
The default, `local`, downloads multilingual MiniLM on first use. The default
`LLM_PROVIDER=fake` echoes a passage instead of generating an answer.

```bash
docker compose up -d --build
docker compose exec web python manage.py migrate
```

Register in the [demo](http://localhost:8000/demo/) and upload the
[lending policy](examples/lending-policy.txt). Once it is `ready`, ask about
`LUMA4827`. Check the source: visitors can borrow a bicycle for three hours
and must return it to the east desk.

## API example

Put a [JWT access token](docs/API.md#authentication) in `ACCESS`. Search the
uploaded policy, then stream a reply in a new conversation with `jq`:

```bash
API=http://localhost:8000/api/v1
curl -fsS "$API/search/" -H "Authorization: Bearer $ACCESS" \
  -H 'Content-Type: application/json' -d '{"query":"LUMA4827","top_k":3}'

CONV=$(curl -fsS "$API/conversations/" -H "Authorization: Bearer $ACCESS" \
  -H 'Content-Type: application/json' -d '{}' | jq -r .id)
curl -N "$API/conversations/$CONV/messages/stream/" \
  -H "Authorization: Bearer $ACCESS" -H 'Content-Type: application/json' \
  -d '{"content":"LUMA4827"}'
```

A completed stream ends in `done`. If generation fails, `error` ends the
stream without saving a partial turn. See the [event contract](docs/API.md#streaming-server-sent-events)
and [Swagger UI](http://localhost:8000/api/docs/).

## Limits

- Search covers only your `ready` documents. Uploads are asynchronous. Poll
  the returned ID rather than re-uploading a pending file.
- Scanned PDFs need OCR first. [Persian PDFs](docs/ARCHITECTURE.md#3-text-from-pdfs-pdfpy)
  from Word, macOS, browsers, LibreOffice and LaTeX are supported, except in
  Nastaliq fonts. DOCX page numbers follow manual breaks, not Word's print
  layout. [Markdown and TXT](docs/API.md#documents) must be UTF-8.
- A citation identifies a source but does not prove the answer is correct.
  The example policy says nothing about late fees.
- Changing the embedding model requires re-embedding. Changing the 384-dimensional
  column or the text-search configuration requires a database migration.

## Production

Upgrade with the steps for [1.9.0](docs/ARCHITECTURE.md#upgrade-from-190),
[1.8.0](docs/ARCHITECTURE.md#upgrade-from-180),
[1.7.0](docs/ARCHITECTURE.md#upgrade-from-170) or
[1.6.0](docs/ARCHITECTURE.md#upgrade-from-160). **Do not replace a 1.6.0 web
container first.** It holds the only copy of its uploads. For a new installation,
read the [deployment notes](docs/ARCHITECTURE.md#production-compose),
[configuration](.env.example) and [security limits](SECURITY.md).

[CI](.github/workflows/ci.yml) runs Python 3.12 and 3.14 against PostgreSQL 16
with pgvector and Redis 7. The [Compose smoke test](tests/smoke_upload.py)
checks upload recovery with a separate worker. See [Contributing](CONTRIBUTING.md)
for tests and dependency updates.

[MIT license](LICENSE)
