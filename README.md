# DocuBot

A RAG knowledge-base backend: upload documents, ask questions, get streamed
answers with citations that point at the exact document and page they came
from.

It is a Django REST application. Uploaded PDFs and text files are processed
asynchronously (extract, chunk, embed, page-aware) into PostgreSQL with
pgvector. Retrieval is hybrid: embeddings for meaning, a Postgres full-text
column for literal terms such as error codes and part numbers, fused with
Reciprocal Rank Fusion. Answers stream token-by-token over Server-Sent Events
and carry `[n]` citations resolved back to real sources. A small zero-build
demo UI ships with the project so you can see all of it working.

![CI](https://github.com/Abolfazlrwm/docubot/actions/workflows/ci.yml/badge.svg)
![Python](https://img.shields.io/badge/python-3.12-blue.svg)
![Django](https://img.shields.io/badge/django-5.2-092E20.svg)
![Postgres](https://img.shields.io/badge/postgres-16%20%2B%20pgvector-336791.svg)
[![codecov](https://codecov.io/gh/Abolfazlrwm/docubot/graph/badge.svg)](https://codecov.io/gh/Abolfazlrwm/docubot)
![Code style](https://img.shields.io/badge/code%20style-ruff-261230.svg)
![License: MIT](https://img.shields.io/badge/license-MIT-yellow.svg)

| Chat with streaming answers and citations | Document library with live processing status |
| --- | --- |
| ![Chat demo](docs/assets/demo-chat.png) | ![Library demo](docs/assets/demo-library.png) |

| Per-key rate limiting | The keys endpoint in Swagger |
| --- | --- |
| ![429 with X-RateLimit headers](docs/assets/rate-limit-429.png) | ![rate_limit in the schema](docs/assets/swagger-rate-limit.png) |

## Inspect a retrieval result

[Compare three rankings in the browser](https://abolfazlrwm.github.io/docubot/#walkthrough)
without running a server. The example uses illustrative keyword and vector
lists, and the same [Python fusion code](apps/chat/ranking.py) as the API.
Check the late-fee question: a hit is not always an answer.

After [setup](#quickstart), upload [this short example](examples/lending-policy.txt)
and wait for `ready`. In the [search API](#api-tour), run each query with
`mode` set to `keyword`, `vector`, then `hybrid`. Keep the same documents
and `top_k`. Use real embeddings for semantic comparisons: the offline fakes
exercise the plumbing, not retrieval quality.

| Query | What you can check against the source |
| --- | --- |
| `LUMA4827` | The literal reference is in the bicycle rule. |
| `How long can I keep a borrowed bike?` | Look for the three-hour limit even though the wording differs. |
| `What is the late fee?` | The source gives no fee. A ranked hit does not establish an answer. |

For a PDF, follow the returned citation back to its page. A text file is
suitable for checking the passage, not PDF pagination. See the
[full-text and vector ranking code](apps/chat/retrieval.py) and
[search response tests](tests/test_search.py).

## What it does

- **Document pipeline.** Upload → Celery → extract → chunk → embed, with
  `acks_late`, a claim step, stale-claim recovery and retry/backoff. A crashed
  worker loses nothing, and re-running a task never duplicates chunks.
  Documents move through `pending → processing → ready | failed`, and a failed
  document can be reprocessed.
- **Hybrid retrieval.** Embeddings catch meaning; a generated `tsvector`
  column with a GIN index catches literal terms. Reciprocal Rank Fusion merges
  the two rankings, so chunks found by both signals surface on top. Pick the
  signal per request with `mode: vector | keyword | hybrid`.
- **Multi-tenancy in SQL.** Every queryset and both retrieval signals are
  owner-scoped; another user's ids 404 like nonexistent ones.
- **Citations you can check.** The model tags claims with `[n]`, the API
  resolves those markers back to documents and pages, and a marker with no
  source behind it is dropped. The API cannot cite a document that was not in
  the context.
- **Streaming.** `POST /messages/stream/` emits `sources`, then `delta`
  tokens, then `done` (with token usage and resolved citations) while still
  persisting the turn. Follow-up questions are rewritten into standalone
  queries before retrieval, best effort with a graceful fallback.
- **Feedback.** Thumbs up/down with an optional comment on every answer, from
  the API or one click in the demo UI.
- **Portable transcripts.** Rename conversations and export any of them as
  Markdown or JSON; every answer keeps the sources it cited, with pages.
- **Account security.** Server-side logout and password change that revoke
  refresh tokens; provider outages answer 503/502 instead of crashing.
- **Traceable.** Every response carries `X-Request-ID` and every log line, in
  the web process and the Celery worker, is stamped with it.
- **API keys.** Personal `dbk_…` keys for scripts, CI and integrations:
  hashed, shown once, read/write scoped, revocable, optionally expiring, with
  usage counters. Keys can never mint other keys. Each
  key owns a per-minute request budget enforced with 429 + `Retry-After` and
  made visible through standard `X-RateLimit-*` headers. A staff-only
  `/api/v1/stats/` endpoint reports usage analytics, including the most-used
  keys.
- **Provider-agnostic AI layer.** Embeddings and LLMs sit behind small
  abstractions (fastembed locally, any OpenAI-compatible endpoint, Anthropic)
  with deterministic offline fakes, so the whole system runs without API keys.
- **Tested.** 440 tests at 96% coverage in the latest CI run (Python 3.12 and 3.14),
  ruff-clean, a warning-free OpenAPI schema, a `pip-audit` dependency scan, and CI that runs
  the suite against live pgvector and Redis services and then boots the Docker
  image and probes its health endpoint.

## Security notes

Every security claim here maps to code and tests you can open. Reporting
policy and design notes live in [SECURITY.md](SECURITY.md).

| Claim | Implementation | Test evidence |
|---|---|---|
| JWT refresh rotation + blacklist | `apps/users/` (SimpleJWT config) | `tests/test_auth.py::test_refresh_returns_new_tokens_and_rotates` |
| Logout and password change revoke sessions | `apps/users/views.py`, `apps/users/services.py` | `tests/test_account_security.py` |
| API keys cannot mint keys; expiry; disabled owners | `apps/apikeys/permissions.py`, `APIKey.objects.usable()` | `tests/test_api_auth.py` — `TestApiKeysCannotManageCredentials`, `TestKeyExpiryAndOwnerStatus` |
| Provider outages fail closed (503/502, no leaked provider text) | `apps/common/exception_handler.py` | `tests/test_dependency_errors.py`, `tests/test_stream.py::TestInBandStreamErrors` |
| Strict CSP on the demo page | `apps/common/demo.py` | `tests/test_demo_page.py` |
| API keys stored hashed, shown once | `apps/apikeys/models.py` — SHA-256 of the raw `dbk_…` key | `tests/test_apikeys.py` — hash matches the raw key, the secret never appears again, lists show masked keys only |
| Key revocation: immediate, idempotent, owner-scoped | `apps/apikeys/views.py` | `tests/test_apikeys.py` — revoke sets `revoked_at`, a second revoke is idempotent, revoking another user's key fails |
| Per-key request budget (429 + `Retry-After`, `X-RateLimit-*` headers) | `apps/apikeys/throttling.py`, `apps/apikeys/middleware.py` | `tests/test_apikeys.py` and `tests/test_throttling.py` |
| Scoped rate limits on auth / chat / search / upload | `apps/common/throttling.py` | `tests/test_throttling.py` — each scope is driven to 429 independently |
| Content-based upload validation | `apps/documents/validators.py` — extension allow-list, size cap, `%PDF-` magic bytes, UTF-8 check | `tests/test_documents.py` — wrong extension, fake PDF (bad magic bytes), non-UTF-8 text, oversized file |
| Multi-tenant owner scoping | owner-filtered querysets in `apps/documents/` and `apps/chat/retrieval.py` | `tests/test_documents.py::test_list_returns_only_own_documents` and the retrieval tests in `tests/test_rag.py` / `tests/test_hybrid.py` |
| Citation integrity (no invented sources) | `apps/chat/` citation resolver | `tests/test_citations.py` — markers with no backing source (`[4]`, `[0]`, `[-1]`) are dropped |
| Prompt-injection mitigation | system prompt in `apps/chat/services.py` treats the context as untrusted data, plus enforced citations | citation enforcement is tested; the prompt-level defense itself is not fuzz-tested yet, documented in [SECURITY.md](SECURITY.md#known-limitations) |

## Architecture

```
                        ┌──────────────────────────────────────────────────────┐
                        │                    Docker network                    │
   upload (PDF/TXT)     │   ┌───────┐  enqueue   ┌────────┐   extract/chunk     │
┌───────────────┐  POST │   │ Redis │◄───────────┤  Celery├───┐ embed (fastembed)│
│      web      ├───────┼──►│ broker│            │ worker │   │ ▼                │
│ Django + DRF  │       │   └───────┘            └────────┘   │ PostgreSQL 16    │
│  - JWT auth   │  ask  │   ┌───────┐   cache                  │ - documents      │
│  - rate limit ├───────┼──►│ cache │◄─────────────────────────┤ - chunks         │
│  - SSE stream │       │   └───────┘                          │   vector(384)    │
└───────────────┘       │                                      │   + HNSW index   │
   /demo/ UI            │                                      └──────────────────┘
                        └──────────────────────────────────────────────────────┘
```

Extraction is page-aware: PDF text is chunked per page, so every chunk can
name its page in a citation. A RAG turn rewrites the follow-up into a
standalone query, retrieves (vector + keyword, RRF-fused, owner-scoped),
builds numbered context blocks with page markers, and asks the LLM under a
citation and anti-injection system prompt. Chunk content is snapshotted into
the message, so chat history survives document deletion or reprocessing.

Deep dive: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) · Endpoint
reference: [`docs/API.md`](docs/API.md).

## Quickstart

```bash
git clone https://github.com/Abolfazlrwm/docubot && cd docubot
cp .env.example .env
docker compose up -d --build
docker compose exec web python manage.py migrate
```

Then open:

| URL | What it is |
| --- | --- |
| http://localhost:8000/demo/ | **Demo UI** — register, upload, chat |
| http://localhost:8000/api/docs/ | Swagger UI (OpenAPI 3) |
| http://localhost:8000/api/v1/health/ | Service health JSON |

> **Offline demo mode:** set `EMBEDDING_PROVIDER=fake` and `LLM_PROVIDER=fake`
> in `.env` to skip the ~220 MB embedding model download and any API keys.
> The default (`EMBEDDING_PROVIDER=local`) downloads the multilingual MiniLM
> model into the `model_cache` volume on first document — it supports Persian.

### Run it with real models

Any OpenAI-compatible endpoint works (OpenAI, Azure OpenAI, Ollama, vLLM,
OpenRouter, ...):

```bash
# .env
LLM_PROVIDER=openai
LLM_BASE_URL=https://api.openai.com/v1   # or http://host:11434/v1 for Ollama
LLM_API_KEY=sk-...
LLM_MODEL=gpt-4o-mini

LLM_PROVIDER=anthropic          # or Anthropic directly
LLM_API_KEY=sk-ant-...
LLM_MODEL=claude-3-5-haiku-latest
```

## API tour

```bash
# Register + login
curl -s -X POST localhost:8000/api/v1/auth/register/ -H 'Content-Type: application/json' \
  -d '{"username":"amy","email":"amy@example.com","password":"correct-horse-42"}'
TOKEN=$(curl -s -X POST localhost:8000/api/v1/auth/login/ -H 'Content-Type: application/json' \
  -d '{"username":"amy","password":"correct-horse-42"}' | jq -r .access)

# Upload a document (validated, processed in the background)
curl -s -X POST localhost:8000/api/v1/documents/ -H "Authorization: Bearer $TOKEN" \
  -F file=@handbook.pdf

# Watch processing status: pending → processing → ready
curl -s localhost:8000/api/v1/documents/ -H "Authorization: Bearer $TOKEN" | jq '.results[0]'

# Hybrid search over your own documents — pick the retrieval signal per request
curl -s -X POST localhost:8000/api/v1/search/ -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"query":"clause 14.3.2b","mode":"hybrid","top_k":3}' | jq

# Chat over the knowledge base
CONV=$(curl -s -X POST localhost:8000/api/v1/conversations/ \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d '{}' | jq -r .id)
curl -s -X POST localhost:8000/api/v1/conversations/$CONV/messages/ \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"content":"How many vacation days do I have?"}' | jq

# Or stream the answer token-by-token (Server-Sent Events)
curl -N -X POST localhost:8000/api/v1/conversations/$CONV/messages/stream/ \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"content":"How many vacation days do I have?"}'

# Rate an answer (thumbs up/down with optional comment)
curl -s -X POST localhost:8000/api/v1/conversations/$CONV/messages/$MSG/feedback/ \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"rating":"up","comment":"exactly what I needed"}' | jq .rating
```

The stream emits: `event: sources` (numbered context blocks with pages), then
repeated `event: delta` (answer tokens), then `event: done` (persisted message
id, token usage, resolved citations). LLM failures surface as `event: error`
and persist nothing.

### Endpoint map

| Method | Path | Auth | Description |
| ------ | ---- | ---- | ----------- |
| POST | `/api/v1/auth/register/` | public | Register (rate-limited) |
| POST | `/api/v1/auth/login/` | public | JWT access + refresh pair |
| POST | `/api/v1/auth/refresh/` | public | Rotate refresh token |
| POST | `/api/v1/auth/logout/` | public (refresh token) | Revoke a refresh token |
| POST | `/api/v1/auth/password/` | JWT only | Change password, revoke every session |
| GET | `/api/v1/auth/me/` | JWT | Current user |
| POST | `/api/v1/documents/` | JWT | Upload PDF/TXT (max 10 MB, content-validated) |
| GET | `/api/v1/documents/` | JWT | List mine (`?status=`, `?search=`, `?ordering=`, `?page_size=`) |
| GET | `/api/v1/documents/{id}/` | JWT | Retrieve one (incl. `chunk_count`) |
| DELETE | `/api/v1/documents/{id}/` | JWT | Delete row + stored file |
| POST | `/api/v1/documents/{id}/reprocess/` | JWT | Re-queue a **failed** document (409 otherwise) |
| POST | `/api/v1/search/` | JWT | Hybrid search: `mode` = `vector` \| `keyword` \| `hybrid`; read-scope API keys may call it |
| GET/POST | `/api/v1/conversations/` | JWT | List / create conversations |
| GET/PATCH/DELETE | `/api/v1/conversations/{id}/` | JWT | Retrieve / rename / delete a conversation |
| GET | `/api/v1/conversations/{id}/export/` | JWT | Transcript as Markdown or JSON (`?as=`), with cited pages |
| GET | `/api/v1/conversations/{id}/messages/` | JWT | Chronological history (paginated) |
| POST | `/api/v1/conversations/{id}/messages/` | JWT | Ask a question → JSON answer + sources + citations |
| POST | `/api/v1/conversations/{id}/messages/stream/` | JWT | Ask → **SSE stream** |
| POST/DELETE | `/api/v1/conversations/{id}/messages/{mid}/feedback/` | JWT | Thumbs up/down (+ comment) on an answer |
| GET | `/api/v1/keys/` | JWT only | List my keys (masked, usage counters, expiry) |
| POST | `/api/v1/keys/` | JWT only | Mint a key (shown once); optional `rate_limit`, `expires_in_days` |
| POST | `/api/v1/keys/{id}/revoke/` | JWT only | Revoke immediately (idempotent) |
| GET | `/api/v1/stats/` | staff | Usage analytics incl. top API keys |
| GET | `/api/v1/health/` | public | DB / cache / Celery status for probes |

List endpoints paginate (`?page=` and `?page_size=`, capped at 100 per page).

## Configuration

Everything is environment-driven (see [`.env.example`](.env.example)):

| Variable | Default | Purpose |
| -------- | ------- | ------- |
| `EMBEDDING_PROVIDER` | `local` | `local` (fastembed) \| `fake` (offline) \| `openai` |
| `EMBEDDING_MODEL` | `paraphrase-multilingual-MiniLM-L12-v2` | 384-dim, multilingual incl. Persian |
| `LLM_PROVIDER` | `fake` | `fake` \| `openai` (any compatible) \| `anthropic` |
| `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` | — | Provider connection |
| `CHUNK_SIZE` / `CHUNK_OVERLAP` | `1000` / `200` | Chunking characters (Persian punctuation aware) |
| `SEARCH_MODE` / `RETRIEVAL_MODE` | `vector` / `hybrid` | Default signal for `/search/` and for RAG answers |
| `FTS_CONFIG` | `simple` | Postgres text-search config (`simple` = language-neutral; changing it needs a migration plus reprocessing) |
| `HYBRID_CANDIDATE_MULTIPLIER` / `HYBRID_RRF_K` | `3` / `60` | Fusion pool size and RRF damping |
| `QUERY_REWRITE_ENABLED` | `1` | Rewrite follow-ups into standalone queries |
| `CHAT_HISTORY_MESSAGES` | `6` | Conversation memory in the RAG prompt |
| `THROTTLE_AUTH` / `THROTTLE_CHAT` / `THROTTLE_SEARCH` / `THROTTLE_UPLOAD` | `30/min`, `60/min`, `60/min`, `60/hour` | Scoped rate limits |
| `APIKEY_RATE_LIMIT` | `120` | Per-minute request budget for API keys (each key may override) |
| `HEALTH_CELERY_CACHE_SECONDS` | `15` | Cache the health endpoint's Celery ping (0 disables) |
| `LOG_LEVEL` | `INFO` | Log verbosity; every line carries the request id |
| `MAX_UPLOAD_SIZE` | `10485760` | Upload cap in bytes |
| `CELERY_TASK_ALWAYS_EAGER` | `False` | Run tasks inline (tests) |

The remaining knobs (`QUERY_MAX_LENGTH`, `RETRIEVAL_MAX_TOP_K`, the HNSW
tuning trio, `PROCESSING_STALE_AFTER_SECONDS`, streaming and timeout values)
are all documented in [`.env.example`](.env.example).

## Testing & quality

```bash
docker compose exec web pytest                                  # 440 tests, ~96% coverage
docker compose exec web ruff check .                            # lint
docker compose exec web ruff format --check .                   # format
docker compose exec web python manage.py makemigrations --check # migrations in sync
```

Tests run with `EMBEDDING_PROVIDER=fake`, eager Celery and a Redis cache, so
no model download or worker is needed; CI (GitHub Actions) runs the same suite
against live `pgvector/pgvector:pg16` and `redis:7` services and then builds
the image, migrates, boots it and waits for its `HEALTHCHECK` to report
healthy.

## Production

```bash
cp .env.example .env     # then set DJANGO_SECRET_KEY, DJANGO_SETTINGS_MODULE=config.settings.prod, POSTGRES_PASSWORD
docker compose -f docker-compose.prod.yml up -d --build
```

Gunicorn + `collectstatic` (WhiteNoise for static files), a hardened worker
with healthchecks, and a Docker `HEALTHCHECK` on the web image against
`/api/v1/health/`. The prod compose file sets `SECURE_SSL_REDIRECT=0` because
TLS termination (and the scheme header) belongs to the reverse proxy you put
in front of port 8000. The production Compose port binds to **127.0.0.1**
by default, so a host-level proxy can reach it without exposing plain HTTP
on every network interface. Keep it private; if your proxy is containerized,
attach it to a private Compose network rather than publishing the web port
publicly. The image runs Python 3.14; CI tests the suite on 3.12.

## Project layout

```
config/              settings (base/dev/prod), urls, celery app, ASGI/WSGI
apps/users/          custom User, JWT auth + registration
apps/documents/      Document + Chunk models, validators, extraction, chunking,
                     processing services, Celery tasks, API
apps/chat/           conversations, retrieval (hybrid: pgvector + FTS + RRF),
                     question rewriting, RAG services, SSE + feedback API
apps/apikeys/        personal keys: hashing, scopes, per-key budgets, headers
apps/common/         error taxonomy, embedding/LLM provider abstractions,
                     throttling, pagination, health view
templates/ + static/demo/   the zero-build demo UI
tests/               440 tests: factories, fixtures, unit + API + N+1 + SSE + fusion
docs/                architecture deep dive, screenshots
```

## Roadmap

- [x] Hybrid search (FTS + vectors, reciprocal rank fusion) — shipped in v1.2.0
- [x] Page-level citations and thumbs feedback — shipped in v1.2.0
- [x] Per-user API keys + usage quotas (keys v1.3.0, per-key budgets v1.4.0)
- [ ] DOCX/Markdown ingestion
- [ ] Answer reranking (cross-encoder) behind a feature flag
- [ ] Retrieval eval harness (golden questions in CI)

## Contributing

PRs welcome! See [CONTRIBUTING.md](CONTRIBUTING.md) for the setup and the
checks CI will run. Security issues: [SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE) © DocuBot contributors
