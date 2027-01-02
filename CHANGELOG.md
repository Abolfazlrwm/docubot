# Changelog

All notable changes to DocuBot are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project adheres to [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- Return `search_query` with every answer: the question that chat searched for. For a
  follow-up it is the one completed from the conversation. The demo shows it above the
  sources. Migration `chat.0003` adds the column in no time, and 1.10.0 can still write
  to the table afterwards.

### Fixed

- Write Persian questions and answers from the right in the demo. Citations and full
  stops were on the wrong side.

## [1.10.0] — 2027-01-02

Questions such as "And if I set it to zero?" only make sense after the one before
them. Chat now finds their passages more often, and the evaluation covers them.

The API, the settings and the database stay as they are. Follow the
[upgrade steps](docs/ARCHITECTURE.md#upgrade-from-190).

### Added

- Continue the evaluated conversations with 128
  [follow-up questions](evaluation/v2/README.md#follow-up-questions) in English and Persian
  and score the replies, on request. The
  [project page](https://abolfazlrwm.github.io/docubot/#answers) shows each one after the
  turns before it.

### Changed

- Search for a follow-up question as typed, as the model completes it, and near the
  passages that the last answer cited. Before, only the completed question counted.
  Without a model, the earlier questions complete it. With a 12B model, correct answers
  to 48 [held-out follow-ups](evaluation/v2/README.md#follow-up-results) rose from 38
  to 42.

### Fixed

- Stop the model from answering a follow-up question when it should only complete it
  for the search. On a CPU that took a 12B model up to four minutes, and the search
  then used the question as typed.
- Mention the earlier questions in the language rule of the prompt. After Persian turns,
  some English questions got a Persian reply.

### Upgrade

- Follow the tested commands for a production Compose installation of
  [1.9.0](docs/ARCHITECTURE.md#upgrade-from-190),
  [1.8.0](docs/ARCHITECTURE.md#upgrade-from-180),
  [1.7.0](docs/ARCHITECTURE.md#upgrade-from-170) or
  [1.6.0](docs/ARCHITECTURE.md#upgrade-from-160).

## [1.9.0] — 2027-01-02

The answers of the chat are now measured with a real language model, not only the
search behind them. Ten passages and a clearer prompt raised the correct answers to
104 held-out questions from 94 to 102.

Stored documents stay as they are. Follow the
[upgrade steps](docs/ARCHITECTURE.md#upgrade-from-180).

### Added

- Score chat answers to the English and Persian evaluation questions with an open
  language model in CI, on request. Key facts decide what is correct, not another
  model. See [how it works](evaluation/v2/README.md#answers) and
  [every reply](https://abolfazlrwm.github.io/docubot/#answers).

### Changed

- Give the model ten passages in chat instead of five (`CHAT_TOP_K`), and a clearer
  prompt. With a 12B model, correct answers to the
  [held-out questions](evaluation/v2/README.md#answer-results) rose from 94 to 102 of
  104. A prompt gets about 700 tokens longer, and `sources` can have ten entries.
  Reranked chat still uses the best five.

### Fixed

- Find the closest chunks in vector and hybrid search no matter what other users
  store. The approximate index is shared, and in a table of 100,000 chunks it
  missed 9% of the five closest for a user with 10,000. Searches over up to 20,000
  chunks (`EXACT_SEARCH_CHUNKS`) now compare all of them. Larger ones still use the
  index, with a longer candidate list. See the
  [measurements](evaluation/v2/README.md#many-users-in-one-table).
- Reply in the language of the question when the passages are in another one. English
  questions about Persian documents sometimes got a Persian answer.
- Say in Persian that nothing was found when the question is in Persian.
- Resolve citations that name several sources at once, such as `[1, 3]`. They were
  missing from `citations`.
- Answer 503 when the language model sends no answer, or only part of one, to
  `POST /conversations/{id}/messages/`. A missing answer ended in a 500, and a
  blank or cut-off one was saved as complete. Streams already reported an error.

### Upgrade

- Follow the tested commands for a production Compose installation of
  [1.8.0](docs/ARCHITECTURE.md#upgrade-from-180),
  [1.7.0](docs/ARCHITECTURE.md#upgrade-from-170) or
  [1.6.0](docs/ARCHITECTURE.md#upgrade-from-160).
- Migration `documents.0009` changes a storage setting of the chunks table. It takes
  no time and leaves existing rows alone. They get the faster layout when their
  document is read again.
- Set `CHAT_TOP_K` if you changed `RETRIEVAL_TOP_K` for chat. Chat now reads that one
  only when it reranks.
- Remove `HNSW_EF_SEARCH=40` from an `.env` that was copied from an older
  `.env.example`. It now applies to every pgvector version.

## [1.8.0] — 2026-12-31

Persian and Arabic PDFs are read in the right order, and chunks are now about as
long as the embedding model reads. On 104 held-out questions, hybrid Recall@5
rose from 0.8942 to 0.9519.

Version 1.7.0 indexed Persian numbers in PDFs backwards. Follow the
[upgrade steps](docs/ARCHITECTURE.md#upgrade-from-170) to read stored documents
again.

### Changed

- Read PDFs with PDFium (`pypdfium2`) instead of pypdf, in a separate process
  with a memory limit. A file that crashes it fails as unreadable and does not
  stop the worker.
- Split documents into chunks of 550 characters with an overlap of 100, instead
  of 1000 and 200. The default embedding model reads 128 tokens and ignored the
  end of most longer chunks. Recall@5 on the
  [held-out questions](evaluation/v2/README.md#results) rose from 0.8942 to
  0.9519 for hybrid search and from 0.7740 to 0.8846 for vector search.
- Match keyword and hybrid queries on 25% of their content words instead of 30%.
  Shorter chunks contain fewer of them.

### Fixed

- Read Persian and Arabic PDFs in reading order. Numbers came out backwards:
  a loan of ۱۴ days was indexed as ۴۱. Latin names and brackets were misplaced,
  and the zero-width joiner was lost. See [what was tested](docs/ARCHITECTURE.md#3-text-from-pdfs-pdfpy).
- Find words that a PDF stores as drawn letter forms, such as the "ﬁ" in
  English papers and most Persian text from browsers. Keyword search missed them.
- Join English words that a PDF breaks with a hyphen at the end of a line.
- Keep the embedding model when Compose replaces a container, and share it between
  web and worker. The `model_cache` volume was mounted where FastEmbed does not
  look, so every new container downloaded about 220 MB before its first search or
  upload. Without a connection to Hugging Face it could do neither.
- Stop `migrate` and `runserver` when `SEARCH_MODE`, `RETRIEVAL_MODE`,
  `EMBEDDING_PROVIDER` or `LLM_PROVIDER` has an unknown value. A typo used to
  surface as an error on the first search, chat or upload. A blank mode means
  the default.
- Find `pip-audit` in `make audit`. The container does not have its install
  directory on `PATH`.

### Security

- Audit the locked dependencies every day. An accepted advisory now fails the
  audit once a fixed release exists.

### Upgrade

- Follow the [tested commands](docs/ARCHITECTURE.md#upgrade-from-170) for a
  production Compose installation of 1.7.0 or
  [1.6.0](docs/ARCHITECTURE.md#upgrade-from-160). 1.8.0 adds no migration to 1.7.0.
- Remove `CHUNK_SIZE=1000` and `CHUNK_OVERLAP=200` from an `.env` that was copied
  from an older `.env.example`. They override the new defaults.
- Then run `python manage.py reembed_documents` in the web container to read all
  ready documents again. Stored passages keep their old text and size until then.
  A document is not searchable until the worker has finished it.
- Mount `model_cache` in web as well if you use your own Compose file.

## [1.7.0] — 2026-12-31

Full questions now find passages in keyword and hybrid search, in English and in
Persian. On 104 held-out questions, hybrid Recall@5 rose from 0.7740 to 0.8942.
The production stack keeps uploads in a volume, recovers stalled documents and
answers other requests while chats stream.

Read the [upgrade steps](docs/ARCHITECTURE.md#upgrade-from-160) first. Version
1.6.0 kept uploads inside the web container, and recreating it deletes them.

### Added

- Upload DOCX and UTF-8 Markdown through the documents API or the demo.
  DOCX citations count manual page breaks, not the printed page layout.
  Markdown is indexed as source on page 1. See [file limits](docs/API.md#documents).
- Optionally rerank ten hybrid candidates for chat with a local multilingual
  cross-encoder and keep the best five. It adds seconds per question and about
  1 GB per web process. [Provision the cache](docs/ARCHITECTURE.md#optional-chat-reranking)
  before enabling `CHAT_RERANK_ENABLED`. Search results and source scores are
  unchanged.
- Check retrieval on English and Persian questions with real embeddings in CI.
  120 of the 272 questions are held out and run only on request. See the
  [results and limits](evaluation/v2/README.md).

### Changed

- Default `POST /api/v1/search/` to hybrid ranking when `SEARCH_MODE` is unset.
  The fields are unchanged, but `score` is a fusion weight, not cosine similarity.
  Set `SEARCH_MODE=vector` or send `"mode":"vector"` to retain the old ranking.
  Chat already defaults to hybrid.
- Match keyword and hybrid queries on 30% of their content words instead of all
  of them. Quote words to [require them](docs/API.md#search).

### Fixed

- Keep the production API responsive while chats stream. Three open streams used
  to block every other request, and an answer that outlasted the Gunicorn
  timeout was cut off. Each web process now has eight threads.
- Share uploads between web and worker in production Compose.
- Recover pending documents and expired claims with Celery Beat. Late workers
  no longer overwrite a newer attempt.
- Rank keyword hits with the stored search vector. The previous query parsed it
  again as English text, which could reorder or zero the scores.
- Find Persian words in keyword search whether they use Persian or Arabic
  letters and digits, and with or without a suffix after the zero-width joiner.
- Reject incomplete provider streams and malformed embedding batches. Preserve
  conversation renames during generation and skip query rewriting in fake mode.
- Isolate the Redis test cache and install the same hash-checked Python lock in
  CI and the Docker image.

### Security

- Update pypdf from 6 to 7.4 for CVE-2026-150312. A crafted PDF could use a large
  amount of memory. PDFs over its safety limits now fail as unreadable instead of
  being retried.

### Upgrade

- Follow the [tested commands](docs/ARCHITECTURE.md#upgrade-from-160) for a
  production Compose installation of 1.6.0.
- Migration `documents.0008` rebuilds the search column. It rewrites the chunks
  table and all of its indexes, including the vector index, and blocks searches
  until it finishes. Documents do not need reprocessing. Migrating back to `0007`
  restores the previous column.
- Run one Celery Beat scheduler. `docker-compose.prod.yml` now includes it.
- Add `--threads 8` to custom Gunicorn commands. The web service can then open
  24 PostgreSQL connections instead of 3.
- An `.env` copied from an older `.env.example` still sets `SEARCH_MODE=vector`.

## [1.6.0] — 2026-12-15

Choose a question and compare keyword, vector and hybrid results in the
[interactive walkthrough](https://abolfazlrwm.github.io/docubot/#walkthrough).
It uses the API's rank-fusion function on illustrative candidate lists, not
a live embedding service. The late-fee example shows why a hit is not proof.

### Added

- A reproducible site fixture built from the lending policy, with a drift test.
- An independent ranking module and tests for equal weights, metadata and empty results.

### Fixed

- Do not index overlap-only chunks when the next paragraph needs the full budget (#20).
- Clarify which scores the vector threshold affects and how the hybrid path runs.

### Upgrade

No database migration or API payload change. Existing indexes are not rewritten.
Reprocess affected documents if you want to remove old overlap-only entries.

## [1.5.0] — 2026-12-06

An engineering-hardening release: a full audit of the codebase, with every
behaviour change covered by regression tests.

### Fixed

- **Citations named the wrong page** for PDFs containing a blank page: blank
  pages were dropped before numbering, so every later page was cited one page
  too early. Extraction now keeps the real page number of every page.
- An embedding-provider outage during search or chat escaped as an **HTTP 500**,
  and inside the SSE endpoint it broke an already-open `200` stream without an
  `error` event. These now answer `503` with `Retry-After` (transient) or `502`
  (permanent), and the stream endpoint retrieves before opening the stream.
- In-band provider errors inside a streamed answer (Anthropic `event: error`,
  OpenAI-compatible `{"error": ...}` chunks) were ignored, so a **truncated
  answer was persisted and reported as complete**. They now end the stream
  with an `error` event and nothing is persisted.
- The OpenAI-compatible embedding provider created a new HTTP client per
  request and never closed it (**connection-pool leak**); malformed provider
  bodies escaped as unclassified exceptions.
- The demo UI rendered conversation history **newest-first and only the first
  20 messages**.
- OpenAPI: the health and stats views lost their documented schemas
  (`@extend_schema` below `@api_view`); schema generation went from 12 errors /
  34 warnings to none.
- Tests mutated shared throttle rates without restoring them, making results
  depend on test order; a conversation-ordering test was clock-resolution
  dependent.

### Security

- API keys can no longer list, create or revoke API keys: a leaked write key
  could previously mint fresh keys and outlive its own revocation.
- API keys of **deactivated users** no longer authenticate.
- The public health endpoint no longer discloses the Django version to
  anonymous callers, and caches its Celery broker ping
  (`HEALTH_CELERY_CACHE_SECONDS`).
- `document_ids` filters are capped at 100 positive ids (previously an
  unbounded `IN (...)` list).
- The demo page is served with a strict Content-Security-Policy and a
  Permissions-Policy.
- The production Compose HTTP port binds to loopback by default.

### Added

- `POST /api/v1/auth/logout/`: revoke a refresh token.
- `POST /api/v1/auth/password/`: change the password and revoke every session.
- Optional API key expiry (`expires_in_days`, `expires_at`, `is_expired`).
- `PATCH /api/v1/conversations/{id}/` to rename, and
  `GET /api/v1/conversations/{id}/export/?as=markdown|json` to download a
  transcript with the cited sources and pages.
- Demo UI: rename / export / delete conversation actions, server-side logout,
  accessibility improvements (labels, live region, focus rings, reduced motion).
- `X-API-Key` security scheme in the OpenAPI document (Swagger "Authorize").
- Request correlation: every response carries `X-Request-ID` (a well-formed
  incoming id is kept), every log line shows it, and Celery tasks inherit the
  id of the request that queued them. New `LOG_LEVEL` setting.

### Changed

- The health payload includes `django` only for staff users.
- Embedding and LLM error responses are produced by one project exception
  handler (`apps/common/exception_handler.py`); the LLM messages are unchanged.

### CI

- Test matrix covers Python 3.12 and 3.14 (the Docker image's interpreter).
- New `pip-audit` dependency vulnerability job.
- OpenAPI schema validated with `--fail-on-warn`.
- CodeQL code scanning (Python + JavaScript, `security-extended`, weekly).
- Release workflow: pushing a `v*` tag publishes the matching CHANGELOG
  section as the GitHub Release.

### Developer experience

- `.gitattributes` enforces LF everywhere (Windows checkouts no longer produce
  CRLF diffs), `.editorconfig`, and a pre-commit config (ruff + file hygiene).
- `make check`, `make schema`, `make audit`, `make precommit`.
- CONTRIBUTING documents commit conventions, the release process and request
  tracing.
- Validate the production Compose file in CI to catch deployment-config drift.

### Upgrade notes

- Run `python manage.py migrate` (adds the nullable `apikeys.expires_at`
  column; metadata-only on Postgres, reversible).
- Integrations that used an API key to manage keys must switch to a JWT login.
- Monitoring that read `django` from the public health payload must
  authenticate as staff.

## [1.4.1] — 2026-12-04

### Fixed

- A very long upload filename or title crashed the upload with a database
  error. Both are now clipped to the column length.
- Read-scope API keys can call `POST /api/v1/search/`. Search is a read over
  the caller's own documents, but its POST verb made it count as a write, so
  read keys were rejected with 403. Other write endpoints are still off
  limits for read keys.
- `DELETE` on the feedback endpoint accepted user messages (which can never
  carry a rating); it now answers 400 the same way POST does.
- The ask endpoint enforced a hardcoded 2000-character limit instead of the
  documented `QUERY_MAX_LENGTH` setting; both chat and search now read the
  same live setting.
- A malformed 200 response from an OpenAI-compatible or Anthropic endpoint
  surfaced as an unhandled `KeyError` (HTTP 500); it is now classified as a
  permanent LLM error and reported through the normal error paths.
- Registration under concurrency: a simultaneous signup with the same
  username or email no longer returns 500; it returns a validation error.
- Feedback `DELETE` on the demo UI and the token-refresh retry in `ask()`
  no longer duplicate the user message or leave a stuck typing indicator;
  logout stops the document and health polling.
- The Docker image's `HEALTHCHECK` failed out of the box under prod settings
  (`SECURE_SSL_REDIRECT=1` redirected the in-container probe to HTTPS).
  The prod compose file now sets `SECURE_SSL_REDIRECT=0`; TLS termination is
  the reverse proxy's job.
- `?page_size=` was documented but silently ignored; list endpoints now
  accept it (capped at 100).

### Changed

- HTTP providers share an `httpx.Client` per endpoint instead of opening a
  new connection pool per request.
- `STREAM_CHUNK_SIZE` is actually read now: it controls the fake/fallback
  streaming granularity it was documented for.
- `EMBEDDING_CACHE_DIR` defaults to fastembed's own cache location instead
  of a path that only exists inside the container.
- Docs: upload status code corrected (201, not 202), health example fixed,
  the streaming example replaced with a real `fetch` reader, architecture
  overview mentions `apps.apikeys`. GitHub Pages workflow bumped to the same
  action versions CI uses.
- Dead code removed (unused PDF extraction path, unused dimension check,
  defensive branches that could never trigger).

## [1.4.0] — 2026-11-09

### Added

- **Per-key rate limiting.** Every personal key owns a sliding 60-second
  request budget: its own `rate_limit` override (1–10000, set at creation)
  or the instance-wide `APIKEY_RATE_LIMIT` default (120/min). Exhausted
  budgets answer **429** with a `Retry-After` header; JWT traffic is never
  metered by it. Backed by the existing cache, zero new services.
- **`X-RateLimit-*` response headers.** `X-RateLimit-Limit`,
  `X-RateLimit-Remaining` and `X-RateLimit-Reset` ride along on every
  key-authenticated response (success or 429), read from the same cache
  bucket the throttle enforces — headers and enforcement can never
  disagree.
- **Usage metering.** Keys now track a lifetime `request_count` alongside
  `last_used_at`; both surface in the keys listing.
- **Analytics: API-key traffic.** `/api/v1/stats/` (staff) now reports
  `api_keys.requests_total` and a `top_keys` ranking (top 5 by usage, with
  masked keys) next to the existing adoption counters.
- Test suite grew from 321 to **330 tests**, coverage up to **95.2%**:
  budget enforcement and 429s, header math on success and rejection,
  JWT immunity, per-key overrides via the API, usage counters and the
  analytics ranking.

## [1.3.0] — 2026-11-08

### Added

- **Personal API keys.** `POST /api/v1/keys/` mints a `dbk_…` secret that is
  shown exactly once and stored only as a **SHA-256 hash**. Keys carry a
  **read/write scope** (`read` may only issue safe methods), can be **revoked**
  instantly (`POST /api/v1/keys/{id}/revoke/`) and record `last_used_at`.
  Every existing endpoint now accepts `X-API-Key` alongside JWT — scripts, CI
  and integrations no longer need to rotate bearer tokens.
- **Admin usage analytics.** `GET /api/v1/stats/` (staff only) returns users,
  documents by status, chunks, messages by role, token totals, the 👍/👎
  feedback ratio, API-key adoption and a zero-filled **14-day activity
  series** — one round of aggregate queries, dashboard-ready.
- Test suite grew from 298 to **321 tests** with coverage steady around 95%:
  key lifecycle, scope enforcement, revocation, invalid-key rejection and
  analytics shape/numbers/access control.

## [1.2.0] — 2026-11-05

### Added

- **Hybrid retrieval engine.** A stored `tsvector` generated column + GIN index
  on chunks adds a Postgres full-text signal alongside the pgvector embeddings;
  `hybrid_retrieve()` fuses both rankings with **Reciprocal Rank Fusion** (RRF
  k=60), so chunks found by both signals surface on top. Every retrieval call
  and endpoint accepts `mode: vector | keyword | hybrid`; RAG answers default
  to `hybrid` (recall matters most there), the search endpoint to `vector`.
  All signals stay owner-scoped in SQL; `FTS_CONFIG=simple` keeps behaviour
  language-neutral (English and Persian alike).
- **Page-level citations.** Extraction is now page-aware — PDF text is chunked
  per page and each chunk remembers its `page`. Context blocks carry
  `(Title, p. N)` markers, `sources` snapshots include the page, and answers
  return a resolved **`citations`** list: the `[n]` markers the model actually
  used, deduplicated, in first-mention order, mapped back to document + page.
  Markers without a real source behind them are silently dropped, so the API
  can never cite a document that was not in the context.
- **Follow-up question rewriting.** Before retrieval, conversation follow-ups
  ("and the second one?") are rewritten into standalone search queries using
  the recent turns (`QUERY_REWRITE_ENABLED`, `REWRITE_MAX_CHARS`,
  `QUERY_REWRITE_MAX_HISTORY`). Strictly best effort: first turns skip the LLM
  entirely, and any rewrite failure falls back to the raw question. The raw
  question is always what gets stored and displayed.
- **Answer feedback.** `POST/DELETE /conversations/{id}/messages/{mid}/feedback/`
  stores thumbs up/down plus an optional comment on assistant messages
  (owner-scoped, assistant messages only). The demo UI grew 👍/👎 buttons on
  every answer.
- Demo UI: source chips now show the page (`Handbook · p. 3`).

### Changed

- Retrieval scoring API: results carry a `match` field (`vector`, `keyword` or
  `both`) and RRF scores (rounded to 6 decimals) replace raw cosine values in
  hybrid mode; `page` added to search results and source snapshots.
- `django.contrib.postgres` is now in `INSTALLED_APPS` (required by the FTS
  column; also satisfies Django 6's `postgres.E005` check ahead of time).
- Test suite grew from 243 to **298 tests** (94% coverage): RRF fusion,
  keyword search, mode plumbing, citation resolution, rewrite behaviour and
  the feedback endpoint each have dedicated suites; the vector-mode ordering
  tests now assert exactly what an approximate ANN scan guarantees.

## [1.1.0] — 2026-11-02

### Fixed

- **`POST /conversations/` returned HTTP 500** — the serializer never set the
  owner, so every create violated the not-null constraint. The view now sets
  `owner` from the authenticated request (`perform_create`).
- `QUERY_MAX_LENGTH` and `RETRIEVAL_MAX_TOP_K` were bound at import time, so
  runtime overrides (ops tuning, tests) were ignored. Both are now validated
  against live settings.
- The fake embedding provider hashed whole strings, making textually related
  documents totally dissimilar — retrieval demos and semantic tests were
  meaningless without a real model. It now embeds hashed **bag-of-words**
  vectors: identical texts match, overlapping texts rank high, unrelated texts
  score ~0. Still deterministic and offline.
- Demo UI: the document-library overlay covered the whole app because
  `display: flex` overrode the `hidden` attribute.
- Project-level static files (`/static/demo/…`) were never discovered —
  added `STATICFILES_DIRS`.

### Added

- **Streaming answers (SSE)**: `POST /api/v1/conversations/{id}/messages/stream/`
  emits `sources` → `delta` → `done` (or `error`) events, persists the turn,
  and keeps partial answers on client disconnect. All LLM providers gained
  `generate_stream()` (real SSE parsing for OpenAI-compatible and Anthropic,
  graceful chunked fallback otherwise).
- **Rate limiting**: scoped DRF throttles on `auth` (login/register/refresh),
  `chat`, `search` and `upload`; rates tunable via `THROTTLE_*` env vars.
  Reads are never metered.
- **Health endpoint**: `GET /api/v1/health/` reports database, cache and Celery
  status; fatal for DB/cache (503), non-fatal for Celery (`degraded`). Used by
  the Docker `HEALTHCHECK`, the worker healthcheck and the demo UI status dot.
- **Demo UI** at `/demo/`: register/login, document library with drag & drop
  upload and live status polling, streaming chat with numbered citations,
  source chips and token usage. Zero build step, vanilla JS.
- GitHub project kit: CI workflow (ruff + migrations + pytest on live
  pgvector/Redis services), `LICENSE` (MIT), `CONTRIBUTING.md`,
  `SECURITY.md`, issue/PR templates, Dependabot, `Makefile`,
  `docker-compose.prod.yml` (gunicorn + collectstatic + healthchecks),
  `docs/ARCHITECTURE.md`, this changelog, and a rewritten README.
- Production static serving via WhiteNoise.

### Changed

- Project name unified to **DocuBot** (API title, README); package layout unchanged.
- Tests: LLM provider stubs now patch where the function is used
  (`apps.chat.services`), N+1 guards reflect the real query count, and test
  fixtures use retrievable sample data. Suite size grew from 212 to 243 tests.

## [1.0.0] — 2026-10 (initial project)

- JWT auth (registration, login, refresh with rotation + blacklist, `/me`).
- Document upload (PDF/TXT) with content-based validation and async processing
  pipeline (extract → chunk → embed) on Celery with idempotent claims, stale
  claim recovery and retry/backoff.
- pgvector storage with HNSW index and filtered-scan tuning.
- Semantic search endpoint and RAG chat over conversations with provider
  abstractions (fastembed / OpenAI-compatible / Anthropic / offline fakes).
- OpenAPI 3 schema + Swagger UI via drf-spectacular; 212 tests with an 85%
  coverage gate.
