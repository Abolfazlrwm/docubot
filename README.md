# DocuBot

Search PDF, DOCX, Markdown and plain text documents. Ask a question through
the Django REST API and get JSON or a stream of server-sent events. A citation
such as `[1]` points to a passage and its source page.

[![CI](https://github.com/Abolfazlrwm/docubot/actions/workflows/ci.yml/badge.svg)](https://github.com/Abolfazlrwm/docubot/actions/workflows/ci.yml)
[![Coverage](https://codecov.io/gh/Abolfazlrwm/docubot/graph/badge.svg)](https://codecov.io/gh/Abolfazlrwm/docubot)

[Try the ranking walkthrough](https://abolfazlrwm.github.io/docubot/#walkthrough) ·
[API reference](docs/API.md) · [Architecture](docs/ARCHITECTURE.md) ·
[Changelog](CHANGELOG.md)

## Retrieval evaluation

The test set asks 120 held-out questions, half in English and half in Persian,
over 73 pages of the Open Source Guides and the Kubernetes docs. The
[first run](https://github.com/Abolfazlrwm/docubot/actions/runs/52831993865)
used multilingual MiniLM and the default settings. Scores average the 104
questions that have an answer:

| Mode | Recall@1 | Recall@3 | Recall@5 | MRR@5 | nDCG@5 |
| --- | ---: | ---: | ---: | ---: | ---: |
| `vector` | 0.5240 | 0.7115 | 0.7740 | 0.6723 | 0.6773 |
| `keyword` | 0.0096 | 0.0096 | 0.0096 | 0.0096 | 0.0096 |
| `hybrid` | 0.5337 | 0.7115 | 0.7740 | 0.6771 | 0.6808 |
| `hybrid`, reranked | 0.6875 | 0.7644 | 0.7740 | 0.7792 | 0.7594 |

Keyword search only returns passages that contain every word of the query. One
question matched, so hybrid is nearly the same as vector here. It helps with
exact codes: in the [first evaluation](evaluation/baseline.json) it found the
`LUMA4827` page that vector search missed. Hybrid is the default for search and
chat. Request `"mode":"vector"` if you rely on cosine scores.

Reordering the same five hybrid hits with a cross-encoder moved the first
correct page up for 19 questions and down for 3. It cannot recover missing
pages. [Chat reranking](docs/ARCHITECTURE.md#optional-chat-reranking) is off by
default, and this run did not measure its latency.

The other 16 questions have no answer in these pages. Vector and hybrid search
returned passages for all of them, so a hit is not proof that an answer exists.

One annotator labelled the questions and nobody else has reviewed them. See the
[labels, scoring and limits](evaluation/v2/README.md). CI checks a separate
[tuning set](evaluation/v2/dev.json) and the original [32 questions](evaluation/corpus.json)
about short fictional pages for regressions. Hybrid finds every relevant page
in the original set, so that set hid these misses.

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
- Scanned PDFs need OCR first. DOCX page numbers follow manual breaks, not
  Word's print layout. [Markdown and TXT](docs/API.md#documents) must be UTF-8.
- A citation identifies a source but does not prove the answer is correct.
  The example policy says nothing about late fees.
- Changing the embedding model requires re-embedding. Changing the 384-dimensional
  column or the text-search configuration requires a database migration.

## Production

**Before replacing an older web container**, back up its uploads. An empty
volume will not migrate existing files. Follow the [upgrade and deployment
notes](docs/ARCHITECTURE.md#production-compose) and review the
[configuration](.env.example) and [security limits](SECURITY.md).

[CI](.github/workflows/ci.yml) runs Python 3.12 and 3.14 against PostgreSQL 16
with pgvector and Redis 7. The [Compose smoke test](tests/smoke_upload.py)
checks upload recovery with a separate worker. See [Contributing](CONTRIBUTING.md)
for tests and dependency updates.

[MIT license](LICENSE)
