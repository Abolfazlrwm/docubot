# DocuBot

Upload a PDF or a UTF-8 text file, search its passages, then ask a question.
The Django API returns an answer as JSON or a stream of server-sent events.
A citation such as `[1]` links to a retrieved passage and its source page.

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

Recall counts the fraction of labelled document-page pairs found in the first
five chunks, averaged over queries. MRR uses the reciprocal rank of the first
correct page, or zero for a miss. Duplicate pages still occupy result slots.

The [fixtures](evaluation/corpus.json) are short, fictional policies and manuals,
not traffic samples. They include literal lookups, paraphrases, cross-language
questions and queries requiring two pages. This tests retrieval, not extraction
or answer quality. CI checks each language and mode against the
[recorded rankings](evaluation/baseline.json).

## Quickstart

```bash
git clone https://github.com/Abolfazlrwm/docubot.git
cd docubot
cp .env.example .env
```

For a demo without model downloads or API keys, set `EMBEDDING_PROVIDER=fake`
in `.env` before starting. `LLM_PROVIDER` already defaults to `fake`: it echoes
a passage instead of generating an answer. The default embedding provider,
`local`, downloads the multilingual MiniLM model on first use.

```bash
docker compose up -d --build
docker compose exec web python manage.py migrate
```

Open the [demo](http://localhost:8000/demo/), register, and upload the
[example lending policy](examples/lending-policy.txt). Once its status is
`ready`, search for `LUMA4827`. The matching rule says a visitor may borrow a
bicycle for three hours and must return it to the east desk.

![Chat with a cited passage](docs/assets/demo-chat.png)

## API tour

[Obtain a JWT](docs/API.md#authentication) and put the access token in
`ACCESS` in your shell. For scripts, a read-scoped [API key](docs/API.md#api-keys)
can also call the search endpoint. Full schema: [Swagger UI](http://localhost:8000/api/docs/).

```bash
API=http://localhost:8000/api/v1
curl -fsS "$API/search/" -H "Authorization: Bearer $ACCESS" \
  -H 'Content-Type: application/json' \
  -d '{"query":"LUMA4827","mode":"keyword","top_k":3}'
```

To stream a reply in a new conversation, use the same access token and `jq`:

```bash
CONV=$(curl -fsS "$API/conversations/" -H "Authorization: Bearer $ACCESS" \
  -H 'Content-Type: application/json' -d '{}' | jq -r .id)
curl -N "$API/conversations/$CONV/messages/stream/" \
  -H "Authorization: Bearer $ACCESS" -H 'Content-Type: application/json' \
  -d '{"content":"LUMA4827","mode":"keyword"}'
```

With matching passages the stream sends `sources`, then `delta` events, then
`done` once the turn is saved. If the upstream model stops early, the stream
ends in `error` and the turn is not saved. The [streaming contract](docs/API.md#streaming-server-sent-events)
distinguishes this from a client disconnect. Messages support feedback, and
conversations can be exported as JSON or Markdown.

## Inspect a retrieval result

| Mode | Ranking | Default for |
| --- | --- | --- |
| `vector` | Cosine similarity in pgvector | Explicit requests |
| `keyword` | PostgreSQL full-text search over a GIN-indexed `tsvector` | Explicit requests |
| `hybrid` | Reciprocal rank fusion of the two lists | Search and chat |

Hybrid recovered the `LUMA4827` page missed by vector search and moved two
Persian matches to first place. This result is specific to the fixtures above.
For cosine scores, request `"mode":"vector"` or set `SEARCH_MODE=vector`.
An existing setting takes precedence over the new default.

Compare the same documents and `top_k` across modes. Try `How long can I keep
a borrowed bike?` with real embeddings. Then ask `What is the late fee?` The
example policy does not specify a fee. A high-ranking passage is not evidence
for a fee, and a resolved citation does not verify a claim.

## Architecture

The web process records an upload, then publishes its ID to Redis after the
transaction commits. A Celery worker extracts text, splits it by page, embeds
the chunks and saves them to PostgreSQL. Beat schedules a recovery scan every
minute for abandoned work. An upload can be `pending` even if its first publish
failed; poll the original document rather than uploading a second copy.

Only the owner's `ready` documents are searched. PDF page numbers include
blank pages. Scanned pages have no OCR support. Chat stores a snapshot of
each retrieved source so that later reprocessing does not change old citations.

## Configuration

See [the environment example](.env.example) for provider endpoints, model
names, rate limits and timeouts.

| Setting | Default | Effect |
| --- | --- | --- |
| `EMBEDDING_PROVIDER` | `local` | FastEmbed, `openai` or `fake` |
| `LLM_PROVIDER` | `fake` | Use `openai` or `anthropic` to generate answers |
| `SEARCH_MODE` / `RETRIEVAL_MODE` | `hybrid` / `hybrid` | Search and chat defaults |
| `CHUNK_SIZE` / `CHUNK_OVERLAP` | `1000` / `200` | Maximum chunk size and target overlap in characters |
| `QUERY_REWRITE_ENABLED` | `1` | Rewrite follow-ups for retrieval; skipped in fake mode |
| `PROCESSING_STALE_AFTER_SECONDS` | `360` | Grace period for pending work and active claims |

Changing the embedding model requires re-embedding existing documents. The
current vector column has 384 dimensions. Changing its size or the text-search
configuration requires a matching database migration.

## Testing & quality

```bash
docker compose exec web pytest
docker compose exec web ruff check .
docker compose exec web ruff format --check .
```

[CI](.github/workflows/ci.yml) installs the same [hash-checked lock](requirements.lock)
as the image and tests Python 3.12 and 3.14 against PostgreSQL 16 with pgvector
and Redis 7. Unit and API tests use eager Celery and fake model providers.
The [Compose smoke test](tests/smoke_upload.py) uses a separate worker and
scheduler to check that a normal upload and a missed publish both become
searchable. It reopens both files after replacing the web container.
See [Contributing](CONTRIBUTING.md) for updating dependencies.

## Production

**Upgrading an existing installation:** pause uploads and drain active jobs.
Before replacing the old web container, back up PostgreSQL and copy its
`/app/media` tree to a protected location. Restore that tree, including the
`documents` directory, to the new `uploads` volume, writable by `appuser`.
Verify the restored paths against the document records before starting the
worker. Mounting an empty volume does not migrate existing files.

For a new deployment, set `DJANGO_SETTINGS_MODULE=config.settings.prod`, a
private Django secret, the database password and allowed hosts in `.env`.
Include `127.0.0.1` for the container health check.

```bash
docker compose -f docker-compose.prod.yml up -d --build
```

The web process mounts `uploads` read-write and the worker mounts it read-only.
This volume is local to one Docker host. Run one Beat scheduler and use shared
storage for a multi-host deployment. Put a TLS-terminating reverse proxy in
front of `127.0.0.1:8000`. A successful [health probe](http://localhost:8000/api/v1/health/)
alone does not confirm that the worker is processing uploads.

## Security notes

See the [reporting policy and limitations](SECURITY.md), [owner isolation tests](tests/test_hybrid.py),
[API key tests](tests/test_api_auth.py), [upload validation tests](tests/test_documents.py)
and [request budget tests](tests/test_throttling.py).

## Roadmap

- Accept DOCX and Markdown documents.
- Test cross-encoder reranking behind a feature flag.

## License

[MIT](LICENSE)
