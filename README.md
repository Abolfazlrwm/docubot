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

[CI run 52810237088](https://github.com/Abolfazlrwm/docubot/actions/runs/52810237088)
compared the same 32 queries (16 English, 16 Persian) over 32 pages using
multilingual MiniLM, pgvector and PostgreSQL full-text search.

| Mode | Recall@5 | MRR@5 |
| --- | ---: | ---: |
| `vector` | 0.9688 | 0.8438 |
| `keyword` | 0.2500 | 0.2500 |
| `hybrid` | 1.0000 | 0.9141 |

Hybrid found the `LUMA4827` page that vector search missed and ranked two
Persian matches first, up from fourth and second. It is the default for
search and chat. Request `"mode":"vector"` if you rely on cosine scores.

Recall averages the fraction of relevant document-page pairs in the first
five chunks. MRR averages the reciprocal rank of the first correct page,
counting misses as zero. Repeated pages consume slots but count once.

These [short policies and manuals](evaluation/corpus.json) are fictional, not
a sample of user traffic. CI checks each mode and language against the
[recorded rankings](evaluation/baseline.json). The evaluation starts with page
text, so it does not test file extraction.

In the [cross-encoder comparison](https://github.com/Abolfazlrwm/docubot/actions/runs/52817838954),
reordering the same hybrid hits raised MRR@5 from 0.9141 to 0.9844. It cannot
recover missing pages. [Chat reranking](docs/ARCHITECTURE.md#optional-chat-reranking)
is off by default; the [rankings](evaluation/reranking.json) say nothing about
latency or the quality of generated answers.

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
