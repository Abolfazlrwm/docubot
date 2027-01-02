# API Reference

All endpoints live under `/api/v1/`. Interactive docs: `/api/docs/` (Swagger UI)
and `/api/schema/` (raw OpenAPI 3).

Endpoints accept a JWT access token (shown below) **or** a personal API
key (`X-API-Key` — see [API keys](#api-keys)):

```
Authorization: Bearer <access token>
```

Every list endpoint is paginated (`?page=` / `?page_size=`, max 100 per page)
and every queryset is scoped to the authenticated user; other users' objects
404 like nonexistent ones.

## Authentication

| Method | Path | Description |
| --- | --- | --- |
| POST | `/api/v1/auth/register/` | Create an account |
| POST | `/api/v1/auth/login/` | Obtain access + refresh tokens |
| POST | `/api/v1/auth/refresh/` | Rotate the refresh token, get a new access token |
| POST | `/api/v1/auth/logout/` | Revoke a refresh token: `{"refresh": "..."}` |
| POST | `/api/v1/auth/password/` | Change password (JWT only); signs out every session |
| GET  | `/api/v1/auth/me/` | Current user profile |

```bash
# Register
curl -X POST http://localhost:8000/api/v1/auth/register/ \
  -H 'Content-Type: application/json' \
  -d '{"username": "ada", "email": "ada@example.com", "password": "a-strong-passw0rd"}'

# Log in -> {"access": "...", "refresh": "..."}
curl -X POST http://localhost:8000/api/v1/auth/login/ \
  -H 'Content-Type: application/json' \
  -d '{"username": "ada", "password": "a-strong-passw0rd"}'

# Refresh (old refresh token is blacklisted — rotation is enforced)
curl -X POST http://localhost:8000/api/v1/auth/refresh/ \
  -H 'Content-Type: application/json' -d '{"refresh": "<refresh token>"}'

# Log out: the refresh token can no longer mint access tokens (401 if reused)
curl -X POST http://localhost:8000/api/v1/auth/logout/ \
  -H 'Content-Type: application/json' -d '{"refresh": "<refresh token>"}'

# Change password -> 204; every outstanding refresh token of the account is revoked
curl -X POST http://localhost:8000/api/v1/auth/password/ \
  -H "Authorization: Bearer $ACCESS" -H 'Content-Type: application/json' \
  -d '{"current_password": "a-strong-passw0rd", "new_password": "an0ther-strong-one"}'
```

Logout and password change revoke **refresh** tokens. An access token already
issued stays valid until it expires (30 minutes), so clients should discard it.
Password change is rate-limited with the `auth` scope, requires the current
password, runs Django's password validators and refuses API-key callers.

## API keys

Personal keys let scripts, CI and integrations call the API without handling
JWT rotation. Create one, copy the secret (shown **only once**), send it as a
header:

| Method | Path | Description |
| --- | --- | --- |
| GET | `/api/v1/keys/` | List my keys (masked, with usage counters) |
| POST | `/api/v1/keys/` | Create a key: `{"name": "ci", "scope": "write", "rate_limit": 60, "expires_in_days": 90}` |
| POST | `/api/v1/keys/{id}/revoke/` | Revoke immediately (idempotent) |

```bash
KEY=$(curl -s -X POST http://localhost:8000/api/v1/keys/ \
  -H "Authorization: Bearer $ACCESS" -H 'Content-Type: application/json' \
  -d '{"name": "ci-bot", "scope": "write", "rate_limit": 3}' | jq -r .key)

curl http://localhost:8000/api/v1/documents/ -H "X-API-Key: $KEY"
```

Keys are stored **hashed** (SHA-256). `scope: read` may issue safe methods
(GET/HEAD/OPTIONS) plus `POST /api/v1/search/`, which reads only the caller's
own documents; `scope: write` can additionally upload, ask and delete.
Revocation takes effect immediately; listing never reveals the secret.

* `expires_in_days` (1–365, optional) bounds a key's lifetime; the listing shows
  `expires_at` and `is_expired`. An expired key answers 401 like a revoked one.
* Keys of a deactivated account stop authenticating immediately.
* Key management (`/keys/` list, create, revoke) and password change **require a
  JWT login** and answer 403 to API keys, so a leaked key can never mint fresh
  credentials for itself.

### Rate limiting and usage metering

Every key owns a **per-minute request budget**. Set `rate_limit` (1–10000)
at creation for a per-key cap, or leave it out to inherit
`APIKEY_RATE_LIMIT` (default 120/min, env-tunable). JWT traffic is never
metered by it. Every response to a key-authenticated request carries:

| Header | Meaning |
| --- | --- |
| `X-RateLimit-Limit` | the key's effective per-minute budget |
| `X-RateLimit-Remaining` | requests still available in this window |
| `X-RateLimit-Reset` | unix epoch at which the window frees up |
| `Retry-After` | on **429** only: seconds until the next allowed request |

The budget is a sliding 60-second window backed by Redis; once it is spent
the API answers `429 Too Many Requests` until the window rolls forward.
Each key also keeps a lifetime `request_count` (exposed in the keys listing
and ranked in the admin `/api/v1/stats/` payload as `top_keys`), so you can
see which integration is eating the traffic.

![Live per-key rate limiting: budget counts down, then 429 with Retry-After](assets/rate-limit-429.png)

## Documents

| Method | Path | Description |
| --- | --- | --- |
| GET | `/api/v1/documents/` | List my documents (`?status=`, `?search=`, `?ordering=`) |
| POST | `/api/v1/documents/` | Upload a document (`multipart/form-data`), returns **201** |
| GET | `/api/v1/documents/{id}/` | Inspect one document |
| DELETE | `/api/v1/documents/{id}/` | Delete document, chunks and stored file |
| POST | `/api/v1/documents/{id}/reprocess/` | Re-queue a **failed** document (409 otherwise) |

```bash
curl -X POST http://localhost:8000/api/v1/documents/ \
  -H "Authorization: Bearer $ACCESS" \
  -F "title=Product Handbook" \
  -F "file=@handbook.pdf"
```

Send `file` and an optional `title`. The default upload limit is 10 MiB per file.

| File | Text indexed | Citation page |
| --- | --- | --- |
| PDF | Embedded text, no OCR | Original page, counting blanks |
| DOCX | Body paragraphs and table cells | Logical page, counting explicit page breaks |
| Markdown (`.md`, `.markdown`) | UTF-8 source, including markup; links are not fetched | 1 |
| TXT | UTF-8 text | 1 |

DOCX page numbers do not follow Word's automatic print layout. Headers,
footers and images are not indexed. Save encrypted or macro-enabled files as
ordinary DOCX first. The expanded main XML part must also fit `MAX_UPLOAD_SIZE`.

A `201 Created` means the file and database row were saved. Processing runs
separately. If publishing to the queue fails, keep the returned ID and poll it
rather than uploading again. The scheduled recovery job retries stale work.

| status | meaning |
| --- | --- |
| `pending` | waiting for dispatch or a worker |
| `processing` | extraction/embedding in progress |
| `ready` | chunks embedded and searchable |
| `failed` | see `error_message`; can be reprocessed |

## Search

```bash
curl -X POST http://localhost:8000/api/v1/search/ \
  -H "Authorization: Bearer $ACCESS" -H 'Content-Type: application/json' \
  -d '{"query": "clause 14.3.2b", "mode": "hybrid", "top_k": 5}'
```

| Field | Type | Notes |
| --- | --- | --- |
| `query` | string | required, ≤ `QUERY_MAX_LENGTH` (validated live) |
| `mode` | string | optional: `vector` \| `keyword` \| `hybrid` (default) |
| `top_k` | int | optional, 1…`RETRIEVAL_MAX_TOP_K` |
| `document_ids` | int[] | optional filter, at most 100 positive ids |

Response: ranked hits with `document_id`, `document_title`, `chunk_index`,
`page`, `content`, `score`, `match` (`vector`, `keyword` or `both`). Only the
caller's `ready` documents are ever searched.

**Retrieval modes**

| Mode | Signal | Best for |
| --- | --- | --- |
| `vector` | pgvector, cosine similarity | meaning (“time off rules”) |
| `keyword` | Postgres FTS over a generated `tsvector` (GIN) | shared words, error codes, part numbers, names |
| `hybrid` | both, fused with Reciprocal Rank Fusion (k=60) | combines literal matches and semantic results |

An omitted or null `mode` uses `SEARCH_MODE` for search and `RETRIEVAL_MODE`
for chat. Both default to `hybrid`. If you filter search results by cosine
similarity, send `"mode":"vector"` or keep `SEARCH_MODE=vector` on the server.

Scores use different scales: cosine similarity, text rank or a fusion weight.
None is a probability. See the [retrieval evaluation](../README.md#retrieval-evaluation)
for a comparison on the same English and Persian queries.

Keyword search skips common English and Persian words and returns passages that
contain at least 25% of the others, best match first. Persian and Arabic forms
of the same letter or digit match each other. Quote a phrase (`"vacation policy"`)
or exclude a word with a minus (`vacation -unpaid`) to switch to websearch
syntax. It requires every word that is not joined with `or`. To require two
separate words, quote each one: `"vacation" "policy"`.

## Chat

If the server enables [chat reranking](ARCHITECTURE.md#optional-chat-reranking),
only hybrid chat changes. Use the order of `sources` for citation numbers, not
`score`: the score remains the original retrieval weight. The search endpoint
and explicit vector or keyword requests do not use the cross-encoder.

| Method | Path | Description |
| --- | --- | --- |
| GET | `/api/v1/conversations/` | My conversations (newest activity first) |
| POST | `/api/v1/conversations/` | Create `{ "title": "..." }` |
| PATCH | `/api/v1/conversations/{id}/` | Rename `{ "title": "..." }` |
| DELETE | `/api/v1/conversations/{id}/` | Delete the conversation and its messages |
| GET | `/api/v1/conversations/{id}/export/?as=markdown\|json` | Download the transcript with cited sources |
| GET | `/api/v1/conversations/{id}/messages/` | Chronological history |
| POST | `/api/v1/conversations/{id}/messages/` | Ask a question, get the full answer as JSON |
| POST | `/api/v1/conversations/{id}/messages/stream/` | Same turn, streamed as **SSE** |
| POST/DELETE | `/api/v1/conversations/{id}/messages/{mid}/feedback/` | Rate an answer thumbs up/down (or clear) |

JSON turn request: `{ "content": "...", "mode": "hybrid", "document_ids": [1, 2] }`
(content ≤ `QUERY_MAX_LENGTH`, 2000 chars by default). Response `201`:

```json
{
  "id": 42,
  "role": "assistant",
  "content": "Reset it from Settings → Security [1].",
  "search_query": "How do I reset my password?",
  "sources": [{"document_id": 7, "document_title": "Handbook", "chunk_index": 3, "page": 12, "score": 0.8123, "snippet": "…"}],
  "citations": [{"number": 1, "document_id": 7, "document_title": "Handbook", "page": 12, "snippet": "…"}],
  "rating": "",
  "rating_comment": "",
  "rated_at": null,
  "model": "gpt-4o-mini",
  "prompt_tokens": 412,
  "completion_tokens": 38,
  "created_at": "2026-11-05T10:00:00Z"
}
```

`sources` holds the passages the model got, ten by default (`CHAT_TOP_K`).
`citations` lists only the ones the answer actually referenced via markers such as
`[1]` or `[1, 3]`, in first-mention order, each carrying the source `page` when known.
The answer is in the language of the question, unless it asks for another one.
`search_query` is the question that chat searched for. A configured remote model first
completes a follow-up such as "And for two?" from the conversation. In fake mode, with
`QUERY_REWRITE_ENABLED=0` or if the model fails, the earlier questions are added to it
instead. Chat also searches for the typed question, and near the passages that the last
answer cited. The order of `sources` comes from all of these searches, so `score` can go
up and down. The saved question stays as typed. `search_query` is empty in the messages
of the user and in answers from an older release.

**Export.** `GET /conversations/{id}/export/` returns a `text/markdown`
attachment (`docubot-conversation-{id}.md`) in which every answer is followed
by the sources it actually cited, with page numbers. `?as=json` returns
`{"conversation": {...}, "messages": [...]}` in the same shape as the
messages endpoint.

**Errors from AI providers.** If the embedding service or the LLM is
temporarily unavailable, or the LLM sends an empty or cut-off answer, the API
answers **503** with `Retry-After`. If the provider rejects the request it
answers **502**. Nothing is persisted in either case. Embedding-provider details
are never echoed to the client. Raise `LLM_MAX_TOKENS` if long answers are cut
off.

### Streaming (Server-Sent Events)

`POST /conversations/{id}/messages/stream/` responds with
`Content-Type: text/event-stream` and emits, in order:

```
event: sources        data: {"search_query": "…", "sources": [{"document_id": 7, "page": 12, "snippet": "…"}]}   # once, first
event: delta          data: {"text": "Reset"}                   # repeated
event: delta          data: {"text": " it from…"}
event: done           data: {"message_id": 42, "content": "…", "search_query": "…", "sources": [...], "citations": [...]}
```

* `done` means the turn is persisted (user + assistant messages).
* Retrieval runs before the stream opens: an embedding outage answers a plain
  **503/502 JSON** response, never a broken `200` stream.
* An upstream failure, a missing end marker or a provider token limit produces
  `error` instead of `done`. Neither message is saved.
* If the client closes the stream after receiving text, the partial answer is saved.
* With no matching context, the only event is `done` with empty sources and citations.

`EventSource` cannot issue a POST, so browsers read the stream manually with
`fetch` (the demo UI does exactly this — see `static/demo/app.js`):

```js
const response = await fetch(`/api/v1/conversations/${id}/messages/stream/`, {
  method: "POST",
  headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
  body: JSON.stringify({ content: question }),
});
const reader = response.body.getReader();
// parse SSE blocks ("event: name\ndata: {...}\n\n") from the chunks the reader yields
```

## Health

| Method | Path | Description |
| --- | --- | --- |
| GET | `/api/v1/health/` | Liveness/readiness for orchestrators (no auth) |

`200` when all vital components are healthy:

```json
{"status": "ok", "components": {"database": "ok", "cache": "ok", "celery": "ok"}}
```

Staff users additionally get `"django": "<version>"`; anonymous callers do not,
so the public endpoint cannot be used to fingerprint the stack. The Celery
probe is a broker broadcast, so its result is cached for
`HEALTH_CELERY_CACHE_SECONDS` (default 15) and probe floods cost one ping per
window.

* Database or cache failing → **503** with `status: "error"` (the service cannot work).
* Celery unreachable → still **200** with `components.celery: "degraded"` (uploads
  stall but the API is alive).
* Used by the Docker `HEALTHCHECK`, the worker healthcheck and the demo UI status dot.

## Rate limits

Writes are throttled per user (scoped buckets, only unsafe methods count):

| Scope | Endpoints | Default | Env override |
| --- | --- | --- | --- |
| `auth` | register / login / refresh / logout / password change | 30/min | `THROTTLE_AUTH` |
| `chat` | ask + stream | 60/min | `THROTTLE_CHAT` |
| `search` | semantic search | 60/min | `THROTTLE_SEARCH` |
| `upload` | document upload / reprocess | 60/hour | `THROTTLE_UPLOAD` |

Exceeding a bucket returns `429 Too Many Requests` with a `Retry-After` header.
Reads (GET/HEAD/OPTIONS) are never metered.

## Usage analytics (admin)

| Method | Path | Description |
| --- | --- | --- |
| GET | `/api/v1/stats/` | Aggregate usage stats (staff only) |

Returns users, documents by status, chunks, conversations, messages by role,
token totals, the feedback ratio (up/down), API-key adoption and `activity_14d` —
a continuous per-day series of assistant messages over the last two weeks.
