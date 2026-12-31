# Security Policy

## Supported versions

| Version | Supported |
| ------- | --------- |
| latest `main` | yes |

## Reporting a vulnerability

Please **do not open a public issue** for security problems.

Open a [private security advisory](https://github.com/Abolfazlrwm/docubot/security/advisories/new) on GitHub, or
reach out to the maintainers directly. Include a description, reproduction
steps, and the affected component (API, worker, demo UI, docker setup).

You will receive an acknowledgement within a few days and a fix timeline once
the issue is triaged.

## Security posture & design notes

DocuBot is a multi-tenant API, and isolation is designed in rather than bolted on:

- **Tenancy is enforced at the query layer.** Every document/chunk/conversation
  queryset is filtered by the authenticated owner; foreign ids 404 exactly like
  nonexistent ones, so ids cannot be enumerated.
- **Retrieval cannot leak across owners.** Vector search runs a single SQL query
  whose `WHERE document.owner = request.user` clause is part of the scan, not an
  afterthought. Injected `document_ids` can only ever narrow the caller's own set.
- **JWT rotation + blacklist**: refresh tokens rotate on every use; used refresh
  tokens are blacklisted. `POST /auth/logout/` revokes a session's refresh
  token, and `POST /auth/password/` revokes every session of the account.
- **API keys are bounded credentials**: stored as SHA-256 hashes, scoped,
  optionally expiring, disabled together with their owner's account, and
  unable to manage keys or passwords (a leaked key cannot mint new keys).
- **AI-provider failures fail closed**: provider outages answer 503/502 without
  echoing provider response bodies; streamed answers interrupted by a
  provider error are reported as errors and never persisted as complete.
- **Demo UI CSP**: the demo page is served with a strict Content-Security-Policy
  (same-origin scripts/styles only, no inline code, `frame-ancestors 'none'`).
- **Health endpoint**: public by design, but it does not disclose the framework
  version to anonymous callers and rate-caps its broker ping through a cache.
- Uploads must pass size, extension and content checks. DOCX processing reads
  the manifest and bounded body XML without extracting files to disk. PDFs are
  read in a separate process with a memory limit, but without a sandbox. Markdown
  is text, not rendered HTML. See the [format limits](docs/API.md#documents).
  Storage paths are randomised per owner and the API has no download endpoint.
- **Prompt injection is mitigated in the system prompt** (document text is
  untrusted data, never instructions) and answers must cite their sources.
- **Rate limits** protect auth endpoints against brute force and chat/search
  against abuse (see `THROTTLE_*` env vars).
- The LLM/embedding provider abstractions never log API keys, prompts or
  document contents; error messages carry lengths and ids only.
- The production Compose stack binds its plain-HTTP web port to `127.0.0.1`
  by default. Keep a TLS-terminating reverse proxy in front; do not publish
  the application port on a public interface without equivalent network
  controls.

## Known limitations

- The demo UI stores JWTs in `localStorage` for simplicity (mitigated, not
  eliminated, by its CSP); production UIs should prefer in-memory tokens with
  silent refresh.
- Logout and password change revoke refresh tokens; an access token already
  issued remains valid until it expires (`ACCESS_TOKEN_LIFETIME`, 30 minutes).
- File storage is local disk (`media/`); swap the `default` entry of `STORAGES`
  to an object store (S3) for multi-node deployments.
- No per-request content scanning beyond the validators listed above.
