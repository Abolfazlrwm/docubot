# Contributing to DocuBot

## Development setup

```bash
git clone <your-fork-url> && cd docubot
cp .env.example .env
docker compose up -d --build
docker compose exec web python manage.py migrate
```

The API is then at http://localhost:8000/api/v1/ and the interactive docs at
http://localhost:8000/api/docs/. The demo UI lives at http://localhost:8000/demo/.

### Running the checks locally

Tests use Redis database 15 in the development stack. Outside Compose, set
`TEST_REDIS_URL` to a dedicated test database. Each test uses its own key
prefix so it never needs to flush a Redis database.

```bash
docker compose exec web ruff check .
docker compose exec web ruff format --check .
docker compose exec web python manage.py makemigrations --check
docker compose exec web python manage.py spectacular --validate --fail-on-warn --file /tmp/schema.yaml
docker compose exec web pytest          # coverage must stay >= 85%
```

`make check` runs the same sequence, `make audit` scans dependencies with
`pip-audit`. CI additionally runs the suite on Python 3.12 and 3.14, builds and
boots the Docker image, and runs CodeQL.

### Reviewing retrieval changes

The Python 3.12 CI job scores two corpora with real embeddings after pytest:
the [original questions](evaluation/corpus.json) and the dev split of
[version 2](evaluation/v2/README.md). Download `retrieval-results` to inspect
the rankings, including misses. The job fails if a recorded score drops for
vector, keyword or hybrid search in English, Persian or the combined set.
Pytest rechecks the recorded ranks without loading the model.

Tune on dev. Once a change is final, run CI manually with `held_out` selected.
Commit that report as `evaluation/v2/test-results.json` and update the README,
whether the scores rose or fell. Never use the test split to choose a setting.

When changing a corpus, label the relevant pages before running the comparison.
Keep difficult examples. For a deliberate change of corpus, model or cutoff,
review the new report before replacing [the baseline](evaluation/baseline.json)
or the [dev results](evaluation/v2/dev-results.json). Never lower a recorded
score just to make a failing check pass.

For a cross-encoder comparison, select `compare_reranker` when running CI
manually. PRs touching ranking, chat orchestration, the evaluation data or the
lock also run it. The additional model is cached separately. On the original
corpus, overall MRR must improve over the same hybrid candidates, neither
language may lose MRR, and recall must stay the same. See the
[recorded comparison](evaluation/reranking.json). Version 2 reranks
`CHAT_RERANK_CANDIDATES` hits, as chat does. It reports that order but does not
gate it, because close scores can swap between runners.

### Reviewing changes to the answers

After a change to the prompt, or to the passages that chat gives the model, run the
Answers workflow on dev. Read the replies that changed in the `answers` artifact, not
only the table. When the change is final, run it once on test. Commit both artifacts as
`evaluation/v2/dev-answers.json` and `evaluation/v2/test-answers.json` and copy the two
tables into the [evaluation README](evaluation/v2/README.md#answer-results). Pytest
scores the recorded replies again and compares the tables.

With `follow_ups` selected, the workflow asks the
[follow-ups](evaluation/v2/README.md#follow-up-questions) instead. Handle their
artifacts, `dev-follow-ups.json` and `test-follow-ups.json`, in the same way. They
continue the recorded answers, so run them again whenever those change.

The project page shows all four files. To see it locally, copy them and the two
question files as the [Pages workflow](.github/workflows/pages.yml) does and run
`python -m http.server -d site`.

### Updating Python dependencies

Edit the direct requirements in `requirements.txt`. The Dependency lock workflow
resolves them with `uv` for Python 3.12 and up. Download the `python-lock`
artifact, review the version changes and commit `requirements.lock` on the PR.
Run the workflow manually to refresh pins within the existing ranges. `uv` is
only needed to resolve the lock; installation uses pip.

The lock is audited on every push and once a day, because advisories and fixed
releases appear without a change here. If an advisory has no fixed release and
the affected code is never used, accept it with that reason in
[scripts/audit_dependencies.py](scripts/audit_dependencies.py). The audit fails
again when a fix is out.

### Git hooks

`make precommit` (or `pip install pre-commit && pre-commit install`) installs
hooks that run ruff and basic file hygiene on every commit. The repository is
LF-only (`.gitattributes`), so Windows checkouts behave like Linux ones.

### Commit messages

Use [Conventional Commits](https://www.conventionalcommits.org/):
`feat:`, `fix:`, `security:`, `perf:`, `refactor:`, `test:`, `docs:`, `ci:`,
`chore:`. The subject says what changed; the body says why.

### Releases

1. Move the `[Unreleased]` notes into a `## [X.Y.Z] — YYYY-MM-DD` section of
   `CHANGELOG.md` and bump `SPECTACULAR_SETTINGS["VERSION"]` (a test checks the
   two agree).
2. Merge to `main`, then push an annotated tag `vX.Y.Z`.
3. The release workflow publishes that CHANGELOG section as the GitHub Release.

### Tracing a request

Every response carries `X-Request-ID`, and every log line (web and worker)
shows it in brackets. Send your own id from a proxy or client to correlate.

## How the codebase is organised

- **Business logic lives in `services.py` modules and dedicated helpers**
  (`chunking.py`, `extraction.py`, `retrieval.py`); Celery tasks and DRF views
  are thin wrappers. If you add behaviour, put it in a service so it stays
  testable without HTTP.
- **Every user-facing change ships with tests.** The suite runs against a real
  Postgres (pgvector) service; embedding/LLM calls use the deterministic fake
  providers, so tests never need network access or API keys.
- **Errors have a contract.** Document processing distinguishes
  `PermanentProcessingError` (never retry) from `TransientProcessingError`
  (retry with backoff). LLM providers follow `LLMTransientError` /
  `LLMPermanentError`. Map new failure modes into this taxonomy.

## Style

- `ruff format` decides formatting — do not hand-format.
- Line length is 100 characters.
- Comments explain *why*, not *what*. Docstrings explain the contract.

## Submitting changes

1. Fork the repository and create a topic branch (`feat/streaming-filters`).
2. Make your change with focused commits.
3. Add or update tests; keep coverage at or above the gate.
4. Update `README.md` / `docs/ARCHITECTURE.md` when behaviour changes.
5. Describe the change, the reason for it and any rollout risk. Link the
   relevant CI result or say which checks are still pending.

## Reporting bugs

Please use the bug report issue template and include the docker compose logs of
`web` and `worker` for backend issues, or the browser console for demo UI issues.

## License

By contributing you agree that your contributions are licensed under the
[MIT License](LICENSE).
