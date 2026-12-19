# Managed Cloudflare deployment

## Status

Experimental; **the existing Docker deployment remains the supported method.**
Do not advertise a Deploy to Cloudflare button until the real app can be
installed, upgraded, restarted and tested in a separate Cloudflare account.
The goal is an instance and persistent data owned by the user, with no
Tayori-operated relay, domain or shared credentials.

## Findings against main at 01d89f9

- Current Python/FastAPI/MCP backend uses synchronous sqlite3, WAL and
  BEGIN IMMEDIATE during authorization, quotas, single-use upload redemption,
  consent records and schema changes.
- Cloudflare Python Workers support FastAPI but run on Pyodide. A local
  pywrangler 1.17.10 package resolution for compatibility date 2026-12-18
  could not find the pinned pydantic-core 2.33.2 WASM wheel.
- Pydantic 2.14.4 resolved for Pyodide, but importing MCP 1.12.4 with it in
  CPython fails because eval_type_backport was removed. Updating MCP to
  1.29.0 also requires updating the FastAPI/Starlette pins. FastAPI 0.141.1,
  MCP 1.29.0 and Pydantic 2.14.4 passed a CPython synthetic tool descriptor
  test, including _meta.openai/fileParams; this is not a full regression test.
- The local Workers emulator could not download its Pyodide bundle because
  pyodide-capnp-bin.edgeworker.net was unavailable in the development
  environment. The isolated probe and CI are intended to test actual runtime
  and storage compatibility before any production dependency change.
- GitHub-hosted workerd successfully started the upgraded runtime and
  returned the probe health/tool metadata; the initial R2 test failed because
  arrayBuffer() already returned a Python memoryview. The probe now uses
  bytes() directly and tests D1 successful batches as well as rollback.
- The ASGI Workers adapter starts/stops lifespan on every request; the MCP
  session manager is single-use. A per-request stateless MCP factory passed
  initialize, repeated tools/list and synthetic tools/call under CPython
  TestClient; the same HTTP requests are covered in the upgraded workerd CI.
- The upgraded SDK rejects the existing testserver Host header (421). The
  local existing backend regression run passed 37/38 tests. Configure exact
  trusted deployment hosts/origins before adopting the new SDK; do not simply
  disable DNS-rebinding protection.
- D1 SQL supports SQLite syntax but not interactive BEGIN/COMMIT or WAL.
  It has a 2,000,000-byte row/BLOB limit, whereas existing attachments support
  10 MiB. A direct database substitution would break transactions and files.
- Containers run the existing Linux runtime but their disk is ephemeral by
  default. Bare SQLite in a Container is not a durable deployment. Snapshots
  are immutable point-in-time captures, not a write-through database.

## Decision: evaluate native Workers first

Separate runtime-neutral business operations from platform I/O; keep Docker
as an equal deployment target. Do not implement a pretend synchronous
sqlite3 shim over async D1 or relax authorization to simplify the port.

1. Run the isolated runtime/storage and MCP HTTP probe under workerd.
   Upgrade dependency pins on a dedicated branch only after all existing
   regressions pass (including native file metadata, PKCE and DCR).
2. Extract domain-level persistence operations and test their contracts,
   starting with request claiming, OAuth token rotation, upload redemption,
   owner/assigner edits and response recording. Preserve SQLite transactions
   in the Docker adapter. Evaluate D1 guarded UPDATE/RETURNING and atomic
   batches, or a SQLite-backed Durable Object for operations that need
   synchronous read/modify/write. Do not split permission checks from writes.
3. Implement private R2 binary storage plus durable metadata, quota
   reservations, hash validation and retry/cleanup reconciliation. Cross-store
   writes are not atomic: only publish a file after durable bytes and metadata
   exist, recheck authorization at completion, make redemption single-use,
   and arrange garbage collection for orphaned bytes. Preserve raw binary
   transfer, five-minute URLs, manual/native fallbacks, and permission checks
   on every download. Do not expose a public bucket or Base64 to agents.
4. Audit remaining platform I/O: DNS-pinned external imports use anyio
   sockets/httpcore and peer checks; Worker fetch cannot be substituted until
   equivalent SSRF prevention is demonstrated. Audit session/key persistence,
   OIDC callbacks, async lifespan, static frontend assets, resource limits,
   action bindings and live data updates. No unverified weakening of security.
5. Provide an authenticated, one-time bootstrap linking the first owner to
   an account-specific deployment secret; never let the first anonymous
   visitor claim the service. Keep local/OIDC login and MCP OAuth separate.
   Use an HTTPS workers.dev origin or optional custom domain; persist signing
   secrets, do not show them in logs, and allow revocation.
6. Add versioned migrations, upgrade+rollback and export/import (including
   attachment byte checksums). Add the official Deploy to Cloudflare button
   only after fresh installation into an actual test account is verified.
   The copied repo does not automatically follow upstream releases; provide
   a tested, explicit upgrade procedure. The README must disclose Cloudflare
   account requirements, any billing setup, limits and ongoing charges.
7. After deployment/docs are ready, create the public GitHub Pages site.

## Release gates

- Existing Docker CI + Chromium tests green; no changes to edge until tested.
- Fresh managed deployment with local authentication and OIDC; correct OAuth
  discovery, dynamic registration, PKCE, rotating refresh and revocation.
- Actual MCP tools/list metadata and cross-agent request/reply, no Base64
  exposure. Test a real image and a binary near the 10 MiB file limit;
  compare SHA-256, deny cross-workspace reads, expired URLs and replay.
- Verify durable state survives restart/cold start, new version and failed
  deployment. Concurrent attempts must not bypass upload quotas, grants,
  action deduplication or question revision matching. Test artifact rendering,
  responsive/fullscreen modes, live updates, editor/assigner access and
  separate input/output hub permissions in a browser.
- Document pricing and measured resource consumption: free-tier request/CPU,
  D1 storage per database and R2 usage; do not promise free hosting until
  confirmed. No platform credentials in source, logs or public artifacts.

## Official references

- [Python FastAPI Workers](https://developers.cloudflare.com/workers/languages/python/packages/fastapi/)
- [D1 SQL transaction semantics](https://developers.cloudflare.com/d1/sql-api/sql-statements/)
- [D1 limits](https://developers.cloudflare.com/d1/platform/limits/)
- [Durable Object transactions](https://developers.cloudflare.com/durable-objects/api/sqlite-storage-api/)
- [R2 binding API](https://developers.cloudflare.com/r2/api/workers/workers-api-reference/)
- [Container disk lifecycle](https://developers.cloudflare.com/containers/concepts/architecture/)
- [Deploy buttons](https://developers.cloudflare.com/workers/platform/deploy-buttons/)
