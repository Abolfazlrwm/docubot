# Architecture

Django saves the upload on disk, records its path and owner in PostgreSQL and
sends its ID through Redis. The worker reads the file from shared storage and writes
searchable chunks. Celery Beat schedules recovery of work that stops progressing.

| App | Responsibility |
| --- | --- |
| `apps.users` | Custom `User` (unique lowercase email), registration, JWT |
| `apps.documents` | `Document` + `Chunk`, upload validation, extraction, chunking, the Celery pipeline |
| `apps.chat` | `Conversation` + `Message`, pgvector retrieval, RAG orchestration, JSON + SSE APIs |
| `apps.apikeys` | Personal `dbk_` keys: hashing, scopes, per-key rate budgets, `X-RateLimit-*` headers |
| `apps.common` | Error taxonomy, provider abstractions (embeddings/LLM), throttling, pagination, health |

## Documents: from upload to vectors

### 1. Upload & validation (`apps/documents/validators.py`)

The server checks the file size and extension before reading the content. It
requires a PDF header, UTF-8 for TXT and Markdown, or a DOCX package with a
Word document part. It does not rely on the client's MIME type. Files are
stored under `documents/<user_id>/<uuid>_<name>`.

For [DOCX](../apps/documents/docx.py), upload validation reads the manifest
and checks the main part's expanded size. The worker repeats those checks and
parses the body. Neither process unpacks the archive to disk or follows links.
Packages are limited to 2048 parts, the manifest to 256 KiB, and each XML tree
to 250,000 elements and 128 levels. DTDs are rejected.

Text runs stay together across formatting changes. A manual page break starts
a new logical page. A paragraph with `pageBreakBefore` also starts a page if
text precedes it. Cached layout markers are ignored. Blank pages still count
when assigning citations. Text and Markdown have one logical page.

### 2. The async pipeline (`services.py` + `tasks.py`)

```
POST /documents/            worker                            Postgres
      │                        │                                  │
      ├─ validate + store      │                                  │
      ├─ Document(pending)     │                                  │
      └─ on_commit ── delay ─► claim: pending→processing          │
                               ├─ extract text by format          │
                               ├─ chunk (550c, 100 overlap)       │
                               ├─ embed (batches of 32)           │
                               └─ delete old chunks + bulk_create ─► Chunk(vector 384)
                                  ready  (or failed + message)
```

In production Compose, `web` writes files to the `uploads` volume and
`worker` mounts it read-only. Both use `/app/media`. Use shared object storage
if the processes run on different hosts.

`transaction.on_commit` avoids publishing an ID that might roll back. It cannot
make Redis and PostgreSQL commit together. A broker failure leaves the saved
row `pending`, so a second upload is unnecessary.

Run one Beat scheduler. Every minute it schedules a scan for old `pending`
rows and expired `processing` claims. The default grace period is 360 seconds
(`PROCESSING_STALE_AFTER_SECONDS`). The scan reserves up to 100 rows with
`SELECT FOR UPDATE SKIP LOCKED`, resets their timestamps, then publishes after
commit. If delivery fails again, the rows become eligible after another grace
period. Recovery needs a working broker, scheduler and worker.

Workers claim a row before extraction and compare `processing_started_at`
before replacing chunks, retrying or recording failure. If the claim changed,
the older worker cannot write its result. Only `pending` and abandoned jobs
are eligible; a `failed` row needs an explicit retry. Replacing the chunks and
marking the document `ready` happen in the same transaction.

A transient failure releases the claim for Celery's retries. A permanent error
or exhausted retry budget marks the document `failed`. Embedding batches must
have one finite vector of the configured size per input. HTTP indices must be a
permutation of the input positions, not just sortable.

### 3. Text from PDFs (`pdf.py`)

A PDF stores drawn glyphs and where they are, not words. PDFium puts English
text together well. In Persian lines it misplaces numbers, Latin names and
brackets, because Word, browsers and LaTeX each draw them in a different order,
and it drops the zero-width joiner. So for every page with Persian or Arabic
letters, `pdf.py` starts from the glyphs:

- It groups them into lines by their baseline and into words by the gaps.
- It reads each line from the right, but numbers and Latin names from the left.
- It adds a joiner between two letters that could connect and do not touch, if
  the first one has the shape it takes at the end of a word.

`letters.py` then turns drawn letter forms and ligatures into the letters people
type. It also cleans text from the other formats.

One page typeset with [seven tools](../tests/files/persian) is a regression test.
Six of the files read exactly like the source. XeLaTeX shows the joiner as a
space. The [comparison on whole articles](../evaluation/v2/README.md#persian-pdfs)
covers more fonts. Known gaps: Nastaliq fonts are not read reliably, some files
from wkhtmltopdf and mPDF have no letter for part of their glyphs, and lines that
Word stretches with kashida get a few joiners too many.

PDFium is native code and the files are untrusted, so the worker reads each PDF
in a separate process with 1 GB of memory. A crash or a decompression bomb fails
that document. The process is not a sandbox: it has the worker's permissions.

### 4. Chunking (`chunking.py`)

A pure recursive splitter with no I/O: paragraphs → lines → sentences → words →
hard cut, keeping trailing separators so merged chunks stay readable, and
packing with overlap (default 550/100 chars). Sentence separators include
Persian/Arabic punctuation (`؟ ؛ ۔`) because the default embedding model is
multilingual and Persian documents are a first-class use case.

The default model reads 128 tokens, about 550 characters of English or Persian,
and ignores the rest of a chunk. With the earlier limit of 1000 characters that
cut 92% of the dev chunks. On the dev questions, limits from 450 to 800 score
about the same and 1000 is worse. A model with a larger window can take longer
chunks: change `CHUNK_SIZE` and run `reembed_documents`.

## Chat: from question to cited answer

### Retrieval (`apps/chat/retrieval.py`)

`retrieval.py` queries the database once **per signal**. Keyword search
uses Postgres full-text rank; vector search uses cosine distance. In hybrid
mode both return a candidate pool (by default three times the result limit).
The cosine threshold applies to the vector pool before fusion, not to keyword
rank or the combined score.

Keyword search drops common English and Persian words (`keywords.py`) and keeps
passages that contain at least 25% of the rest. Without that floor, a passage
that shares one word would weigh as much in the fusion as a close vector match.
The share was chosen on the [dev questions](../evaluation/v2/README.md). Quotes
or a leading minus switch to PostgreSQL's websearch syntax instead.

The generated `search` column folds Persian and Arabic letter variants, digits,
short vowels and the zero-width joiner before `to_tsvector`. `spelling.py` holds
the table for both the column and the query, so changing it takes a migration
that rebuilds the column.

The query below is the vector part only:

```sql
SELECT ..., (embedding <=> $query) + 0 AS distance
FROM documents_chunk
JOIN documents_document ON ...
WHERE owner = :me AND status = 'ready'   -- tenancy + readiness INSIDE the scan
ORDER BY distance
LIMIT :top_k;
```

- **Tenancy is part of the scan**, not a post-filter: injected `document_ids`
  can only narrow the caller's own set, never widen it.
- **Exact up to 20,000 chunks.** With `+ 0`, PostgreSQL cannot use the HNSW index
  and compares every chunk that passes the filter. The index covers all users and
  applies the filter to its candidates afterwards, so other users' chunks decide
  which of yours it finds. It [missed 9%](../evaluation/v2/README.md#many-users-in-one-table)
  of the five closest chunks for a user with 10,000.
- **HNSW beyond that.** Comparing more than `EXACT_SEARCH_CHUNKS` takes too long, so
  larger searches drop the `+ 0`. They use a long candidate list (`HNSW_EF_SEARCH`)
  and, on pgvector ≥ 0.8, iterative scans, which can return rows slightly out of
  order. DocuBot sorts them again. The index can still miss close chunks.
- **Whole rows.** PostgreSQL moves values out of rows over 2 KB, here mostly the
  embeddings. The table raises that limit to one page (`toast_tuple_target`), so an
  exact search finds them in place. Over 20,000 chunks it took
  [32 ms instead of 60](https://github.com/Abolfazlrwm/docubot/actions/runs/52985656421).

### Combining rankings (`apps/chat/ranking.py`)

The immutable result type and reciprocal rank fusion have no ORM or model
dependencies. A chunk receives weight for each ranking it appears in, with
`HYBRID_RRF_K` damping the contribution of the highest ranks. The combiner
sorts by the full weight, breaks ties by chunk ID, limits the results, then
rounds the displayed score. The score is not a confidence estimate.

Run `python -m scripts.build_search_example` from the repository root to
refresh the [interactive walkthrough](https://abolfazlrwm.github.io/docubot/#walkthrough).
The builder uses the paragraphs of the example policy as teaching passages
and hand-picked signal orders, **not** a database or an embedding benchmark.
A regression test compares the checked-in data with the generator output.

### Optional chat reranking

`CHAT_RERANK_ENABLED=1` scores `CHAT_RERANK_CANDIDATES` hybrid hits, ten by
default, and keeps the best `RETRIEVAL_TOP_K` before the prompt is numbered. JSON
replies and streams use the same order. Each source keeps its original fusion
score. The cross-encoder sees the retrieval query after any rewrite and only
passages that user may search. The search endpoint does not change, so chat can
cite a passage that search ranks lower.

Cost keeps it off by default. In GitHub Actions, ten candidates took a median of
0.7 and 1.5 seconds on two CPU types with two threads, against 15 to 25
milliseconds for the hybrid search. With the earlier chunks of 1000 characters, six
CPU types ranged from 1.2 to 4.9 seconds. The slowest one lacks AVX-512 VNNI. Time
grows with the number and length of the candidates. Each web process needs about
1 GB more memory, and its threads share the model. Three smaller multilingual
models were faster but ranked the dev questions clearly worse. See the
[held-out results](../evaluation/v2/README.md#results) for what it gains.

A 12B model did not
[answer more questions](../evaluation/v2/README.md#changes-to-the-answers) with five
reranked passages than with ten in hybrid order. The prompt is about 550 tokens shorter,
though, which matters if the tokens cost more than the seconds.

Requests never download the encoder. Put it in the `model_cache` volume before
enabling the setting:

```bash
docker compose -f docker-compose.prod.yml exec web python -c \
  'from fastembed.rerank.cross_encoder import TextCrossEncoder as Encoder; Encoder("BAAI/bge-reranker-v2-m3-int8", lazy_load=True)'
```

Outside Compose, set `RERANKER_CACHE_DIR` to a FastEmbed cache that the web
process can read, filled with the locked FastEmbed version. Each web process
loads its own encoder on the first eligible turn with at least two passages.

Missing weights, failed inference or incomplete scores leave the hybrid order
intact and emit a warning. The evaluation fails instead, so a missing model
cannot count as a measurement. CI fills the runner cache and calls the same
offline loader as the web process.

### RAG orchestration (`apps/chat/services.py`)

- Context blocks are numbered `[1] … [n]` between `CONTEXT START/END` markers. The
  model gets the ten best passages (`CHAT_TOP_K`), or the five that the
  cross-encoder puts first.
- The prompt asks the model to use only the retrieved passages, cite them and
  treat their contents as data. Resolving `[n]` verifies a source exists, not
  that the source supports the claim.
- The last line of the prompt is about the language of the reply. Without it, an
  English question about Persian passages sometimes gets a Persian answer. See
  [what was tried](../evaluation/v2/README.md#changes-to-the-answers) before
  changing the wording or the number of passages.
- Conversation history (last `CHAT_HISTORY_MESSAGES`) is included for
  [follow-ups](#follow-up-questions-appschatrewritepy).
- Only after generation does the service lock the conversation, append both
  messages and update the timestamp in one transaction. It assigns a title only
  if the row is still untitled and unchanged since the request started.
- `sources` is a JSON **snapshot** (title, chunk index, score, 300-char
  snippet), deliberately not a FK: chunks are deleted and recreated on
  reprocessing, and chat history must survive that.

### Follow-up questions (`apps/chat/rewrite.py`)

"And if I set it to zero?" shares no word with the passage that answers it. In the
middle of a conversation, chat merges three searches by rank:

1. The question as typed. A new subject needs nothing else.
2. The question as the language model rewrites it, from the last
   `QUERY_REWRITE_MAX_HISTORY` messages.
3. The rewritten question again, but only within 15 passages of one that the last
   answer cited. Most follow-ups are about the same part of a document, so this also
   finds the passage when the rewritten question misses the point.

The model gets the conversation as one text. Sent as chat messages, a 12B model often
went on with the conversation and answered the question. Without a rewritten question
(offline provider, `QUERY_REWRITE_ENABLED=0`, an error) the second search is left out
and the earlier questions are added to the typed one for the third. See
[what each search adds](../evaluation/v2/README.md#changes-to-the-follow-ups). An answer
keeps the rewritten question as `search_query`, and the demo shows it above the sources.
When an answer misses the point, that tells a bad rewrite from a bad search.

### Streaming (`/conversations/{id}/messages/stream/`)

Server-Sent Events over `StreamingHttpResponse`:

```
event: sources   data: {"sources": [...]}     # what was retrieved, numbered
event: delta     data: {"text": "..."}        # repeated, token-ish chunks
event: done      data: {"message_id": ...}    # turn persisted, usage included
event: error     data: {"detail": "..."}      # LLM failure; nothing persisted
```

An OpenAI-compatible stream must end with `[DONE]`; Anthropic sends
`message_stop`. An early EOF, malformed JSON, empty answer or token limit
produces `error`, not `done`, and neither message is saved. The JSON endpoint
answers 503 to an empty or cut-off reply. If the downstream client disconnects,
the text already streamed is saved as a partial answer.
Without context, the service skips generation and sends only `done`.

## AI provider abstractions (`apps/common/ai/`)

Both embeddings and LLMs sit behind small ABCs with a deterministic `fake`
implementation. This is what makes the test suite hermetic and offline demos
possible:

| Provider | Embeddings | LLM |
| --- | --- | --- |
| `fake` | hashed bag-of-words, normalized (related texts are close) | echoes context, cites `[1]` |
| `local` | fastembed ONNX, loaded once per process | — |
| `openai` | any `/embeddings` endpoint | any `/chat/completions` endpoint |
| `anthropic` | — | `/v1/messages` |

Error contracts mirror each other (`Permanent/TransientProcessingError` vs
`LLMPermanentError/LLMTransientError`) so retry policy is decided by
classification, not by call sites. Log lines carry lengths and ids only — never
keys, prompts or document contents.

## Cross-cutting concerns

- **Dependency failures** (`apps/common/exception_handler.py`): the project DRF
  exception handler maps the provider error taxonomy onto HTTP: transient
  embedding/LLM failures → 503 + `Retry-After`, permanent ones → 502. The SSE
  endpoint runs rewrite + retrieval *before* opening the stream so these
  failures surface as real status codes; LLM failures during generation
  (including in-band provider `error` events) become an `error` event and
  nothing is persisted.
- **Request tracing** (`apps/common/request_id.py`): the outermost middleware
  assigns `X-Request-ID` (keeping a valid incoming one), a logging filter adds
  it to every record, the SSE body keeps it while streaming, and Celery
  `before_task_publish`/`task_prerun` signals carry it into the worker.
- **Credentials** (`apps/apikeys/permissions.py`): `INTERACTIVE_USER_ONLY`
  guards key management and password change, so an API key can never mint
  credentials. `APIKey.objects.usable()` is the single definition of "may
  authenticate" (active, not revoked, not expired, owner active).

- **Rate limiting** (`apps/common/throttling.py`): DRF `ScopedRateThrottle`
  scopes (`auth`, `chat`, `search`, `upload`) with env-tunable rates. The
  `WriteMethodsRateThrottle` subclass meters only unsafe methods, so reading
  history never burns the chat bucket.
- **Health** (`/api/v1/health/`): public, cheap, JSON. DB and cache failures
  return 503 (fatal for a probe); a missing Celery worker is `degraded` but
  keeps the API 200. The Docker image's `HEALTHCHECK` uses it.
- **Settings**: `base.py` holds everything env-driven; `dev.py`/`prod.py` differ
  only in DEBUG/SECURE settings, so prod drift is visible in one file.
- **Static files**: WhiteNoise serves the demo UI's assets in production;
  `STATICFILES_DIRS` picks up the root `static/` folder. The demo page itself
  is served by `apps/common/demo.py` with a strict CSP; a test keeps the
  template and script free of inline code so the policy cannot silently break.
- **Conversation export** (`apps/chat/export.py`): a pure renderer that keeps
  each answer's *cited* sources (via `extract_citations`) with page numbers.

## Production Compose

For a new deployment, set `DJANGO_SETTINGS_MODULE=config.settings.prod`, a
private Django secret, a database password and `DJANGO_ALLOWED_HOSTS` in `.env`.
Include `127.0.0.1` in the hosts for the container health check.

```bash
docker compose -f docker-compose.prod.yml up -d --build
```

Gunicorn runs three web processes with eight threads each. A chat stream holds
one thread and one PostgreSQL connection until the answer ends, so 24 requests
can be open at once. Do not drop `--threads` from a custom command. With one
thread per process, three open streams block every other request, including the
health check, and an answer that outlasts `--timeout` is cut off. Raising the
number of processes or threads also raises the connections PostgreSQL must
accept.

The web process mounts `uploads` read-write and the worker mounts it read-only.
Both use `model_cache`, so a new container does not download the embedding model
again. These volumes are local to one Docker host. Run one Beat scheduler and use
shared storage for a multi-host deployment. Terminate TLS at a reverse proxy in
front of `127.0.0.1:8000`. The [health endpoint](http://localhost:8000/api/v1/health/)
can still return HTTP 200 with a degraded worker. Check the response body.

### Upgrade from 1.9.0

There is no migration and no setting to change. Run this in the checkout that runs
1.9.0:

```bash
export COMPOSE_FILE=docker-compose.prod.yml
git fetch --tags
git checkout v1.10.0
docker compose build
docker compose up -d --wait
```

To go back, check out `v1.9.0` and repeat the last two lines.

### Upgrade from 1.8.0

These commands save the database and start 1.10.0. Run them in the checkout that
runs 1.8.0:

```bash
export COMPOSE_FILE=docker-compose.prod.yml
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > docubot-1.8.0.sql
git fetch --tags
git checkout v1.10.0
sed -i.bak '/^HNSW_EF_SEARCH=40$/d' .env
docker compose build
docker compose up -d --wait
```

The `sed` line removes a candidate list that is too short now. An `.env` copied
from the `.env.example` of 1.7.0 or older still sets it. The new web container
applies migration `documents.0009`, which changes how PostgreSQL stores new chunks
and leaves the old ones alone. Documents stay searchable. To get the faster layout
for them too, run `docker compose exec web python manage.py reembed_documents` at a
quiet time. A document is missing from search until the worker has read it again.

### Upgrade from 1.7.0

Version 1.7.0 read Persian numbers in PDFs backwards and made chunks longer than
the embedding model reads. These commands save the database, start 1.10.0 and read
every document again. Run them in the checkout that runs 1.7.0:

```bash
export COMPOSE_FILE=docker-compose.prod.yml
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > docubot-1.7.0.sql
git fetch --tags
git checkout v1.10.0
sed -i.bak '/^CHUNK_SIZE=1000$/d; /^CHUNK_OVERLAP=200$/d; /^HNSW_EF_SEARCH=40$/d' .env
docker compose build
docker compose up -d --wait
docker compose exec web python manage.py reembed_documents
```

The `sed` line removes old defaults that an `.env` copied from an older
`.env.example` still sets. A document is missing from search until the worker has
read it again, so choose a quiet time. If one ends as `failed`, its
`error_message` says why.

### Upgrade from 1.6.0

Version 1.6.0 kept uploads inside the web container, so recreating it deletes
them. These commands save the database and the uploads, copy the uploads to the
new volume, start 1.10.0 and read every document again. Run them in the checkout
that runs 1.6.0. The API is down until the web container has started.

```bash
export COMPOSE_FILE=docker-compose.prod.yml
docker compose stop web worker
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > docubot-1.6.0.sql
docker compose cp web:/app/media media-1.6.0
git fetch --tags
git checkout v1.10.0
sed -i.bak '/^CHUNK_SIZE=1000$/d; /^CHUNK_OVERLAP=200$/d; /^HNSW_EF_SEARCH=40$/d' .env
docker compose build
docker compose run --rm --no-deps -v "$PWD/media-1.6.0:/old:ro" web cp -R /old/. /app/media/
docker compose up -d --wait
docker compose exec web python manage.py reembed_documents
```

Skip the `cp` and `run` lines if nobody has uploaded a file. The new web
container applies migration `documents.0008`, which rewrites the chunks table.
Keep the dump and the copy until you have opened a few old documents.

The 1.6.0 worker could not read files uploaded through the web container.
[Reprocess](API.md#documents) documents that failed for that reason.

An existing `.env` keeps its values. One copied from an older `.env.example`
still has `SEARCH_MODE=vector`. Unless a client needs cosine scores from
`/search/`, switch it to the new default:

```bash
sed -i.bak 's/^SEARCH_MODE=vector$/SEARCH_MODE=hybrid/' .env
docker compose up -d --wait
```

## Testing strategy

| Layer | How |
| --- | --- |
| Chunking and normalization | Unit tests on text, including Persian punctuation |
| Services (processing, retrieval, RAG) | DB-backed tests with fake providers |
| [Retrieval evaluation](../evaluation/v2/README.md) | Score English and Persian questions with real embeddings on the Python 3.12 runner; the test split runs only on request |
| [Answer evaluation](../evaluation/v2/README.md#answers) | Ask the same questions through the chat service with an open language model, only on request |
| API contracts | DRF `APIClient`, real JWT flow |
| Isolation & tenancy | dedicated owner-leak tests |
| Performance regressions | `django_assert_max_num_queries` N+1 guards |
| SSE | streaming content parsed and asserted event-by-event |
| Concurrent turns | Separate PostgreSQL connections for renames and overlapping requests |
| CI | Python 3.12 and 3.14, PostgreSQL 16 with pgvector, Redis 7 with isolated test keys |
| Production Compose | A normal upload and a missed publish must both become searchable via a real worker, and the API must answer while more requests are open than there are web processes |
