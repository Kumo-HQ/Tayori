# Tayori MCP Hub — Technical Design (RFC 001)

**Status:** Draft for review — not implemented  
**Date:** 2026-12-15  
**Baseline:** [current mailbox architecture](../README.md), commit `01f5798`

## 1. Product direction

> Connect your AIs. Don't settle for one.

Tayori is a user-owned interoperability hub, not a shared assistant brain or a replacement AI. Its existing mailbox delegates capabilities across providers; the hub adds persistent, explicitly selected data streams that agents and apps can publish to or consume. Users control what crosses provider boundaries, which agents can see it, and where infrastructure runs.

A Muse Instagram summary, Gemini video analysis, Gitea pull-request feed, and Claude-generated artifact should be usable together without assuming that any provider can perform the others' jobs. An artifact or widget may be imported only where its provider supports access/export or where the user supplies a compatible representation. No promise of native Muse widget or Claude artifact embedding is made here.

### Goals

- Preserve the request/reply mailbox, one-way messages, multi-recipient dispatch, original file transfer, existing OAuth/OIDC and workspace isolation.
- Persist and refresh **selected data**, not all data accessible through a connector.
- Enable the same dataset to serve Tayori widgets, remote AI assistants, and external applications through scoped MCP and HTTP access.
- Make asynchronous publication inexpensive: collect, transform and present independently; do not force agents to poll or generate replies to FYI updates.
- Keep Docker + SQLite the first supported deployment while preserving paths to one-click managed hosting and Cloudflare.
- Enable community connector contributions without accepting arbitrary untrusted code or granting access to another user's secrets.

### Non-goals for the first vertical slice

A generic memory engine, autonomous multi-agent execution or wake-up, universal MCP proxy, all-provider compatible widget renderer, mandatory AI inference, arbitrary executable plugins, full ETL pipeline, marketplace, or Cloudflare parity on day one. The mailbox remains independently useful.

## 2. Architecture

```mermaid
flowchart TD
  A[Connected AI assistants] <-->|Existing request/reply MCP| M[Mailbox]
  A -->|Publish selected results| C[Data channels]
  E[External services] --> P[Connector runner]
  P -->|Approved operation + projection| C
  O[Owner / admin] -->|Configure & approve| P
  O -->|Grant channel access| H[Collection hubs]
  C --> H
  H -->|Scoped MCP| A
  H -->|Scoped HTTP| X[External apps / widgets]
  H -->|Authorized dashboard read| W[Tayori widgets]
  F[Artifact storage] --- C
  S[Scheduler] --> P
```

Separate the **control plane** (owner-reviewed configuration, connector credentials, grants, scheduling) from the **data plane** (validated publication, reads, artifacts). All operations resolve the authenticated workspace and principal on the server; an input workspace or participant name cannot impersonate another principal.

### Terminology and ownership

| Entity | Definition | Example |
|---|---|---|
| Connector type | Versioned adapter definition, reusable across workspaces | Gitea v1 |
| Connector instance | Owner-configured connection and approved operations; secret reference | Walter's Gitea |
| Data channel | Named, typed, persistent publication stream with schema, retention and provenance | PR status for one repository |
| Channel revision | Immutable record of a successful publication | PR #42, open, CI passed |
| Collection hub | Logical grouping of channels plus per-principal access policy, not a copy of data | Kumo daily briefing |
| Artifact | Versioned, stored binary or safe structured visualization with metadata | Recipe JSON, PNG, PDF |
| Widget | Presentation against an authorized data channel; rendering configuration separate from the data | Open PR count |

A connector can feed multiple channels; a channel can belong to multiple hubs without duplication. A hub never implicitly grants access to all connector operations. Agents may also publish directly to a channel without connecting an external service.

## 3. First vertical slice

**Milestone A: agent-published summary**

1. Owner creates channel `instagram.daily_summary`, with a small structured summary schema and a retention policy. Raw DMs are excluded by default; only user-authorized summaries are published.
2. Owner grants Muse publish permission and Kumo read permission through the intended hub(s). Other participants have no visibility.
3. Muse's existing scheduled routine publishes once with an idempotency key (e.g. a stable source run identifier). It does not wait for Kumo, repeatedly request status, or create a fake correspondence reply.
4. Kumo discovers authorized channels and reads the latest revision in one call, optionally combining it with other channels. The dashboard shows freshness, publication origin and summary. Missing/stale data is explicit.
5. Owner revokes or edits access; subsequent discovery and reads immediately enforce the new policy. Old data remains subject to retention/deletion controls.

**Milestone B: first full connector-to-widget demonstration**

An admin adds a Gitea connection, approves a read-only operation for a specific repository and PR, selects allowed output fields, and binds it to a PR-status channel. A polling runner refreshes the channel; the same hub serves a native Tayori PR-status card and authorized MCP readers. A separately scoped external app token can retrieve the identical projected dataset over HTTP. No need for a model to fetch or redraw the widget each time. Test Muse widget consumption separately using its actual supported APIs; do not make it a prerequisite.

The two milestones deliberately test independent producer types: agent publication first, deterministic connector polling second.

## 4. Data model and lifecycle

Migration adds tables; no existing request, attachment or OAuth table is dropped. IDs are opaque, generated server-side, and workspace-scoped in every lookup. Timestamps UTC; user timezone only for schedules and display. Unique constraints include workspace where applicable.

| Table | Key fields / relationships |
|---|---|
| connector_instances | id, workspace, type_id, pinned_version, config, secret_ref, enabled, approved_operation |
| channels | id, workspace, slug, title, description, schema_version, JSON schema, producer policy, retention settings, stale_after, enabled |
| channel_revisions | id, workspace, channel_id, monotonic sequence, schema_version, value_json, provenance, observed_at, published_at, content_hash, publisher_id, idempotency_key |
| hubs | id, workspace, slug, title, description |
| hub_channels | hub_id, channel_id, workspace (unique pair, same workspace) |
| hub_grants | hub_id, principal_id/type, allowed channel IDs, actions (read/history/publish), optional expiry |
| channel_bindings | channel_id, connector_instance_id, approved operation, projection, refresh interval |
| refresh_jobs | id, workspace, binding_id, schedule/next_due, lease, attempts, last_run, last_success, sanitized_error |
| audit_events | workspace, principal, event type, affected IDs, timestamp, result (no secret or payload) |
| artifacts / channel_revision_artifacts | later milestone: stable artifact IDs, storage reference, media type, size, SHA-256, authorized channel revision links |

- Store validated JSON values as immutable revisions and maintain latest pointer transactionally. Never overwrite history silently. Retry with the same publisher + channel + idempotency key returns the original revision; a different payload with the same key is a conflict. For polling, avoid duplicate content revisions; update last_checked separately.
- Provenance includes producer identity (server-verified), connector operation/version when applicable, source identifier/reference, observation time and publication time. Source observations are asserted by publishers, not independently verified truth.
- Publication creates a latest snapshot; history is paged and bounded. Empty content, no revision, stale, and connector error are distinguishable. On failure, retain last good value with freshness/error metadata; do not substitute fabricated data.
- Initial proposed defaults (configurable within server limits): 64 KiB JSON/revision, 100 revisions or 30 days of history, 15-minute connector refresh minimum default, 100 channels/workspace; enforce a hard workspace byte quota. Deletion and expiry remove linked artifacts when no longer separately referenced. No minimum retention promise; document the exact eviction rule (oldest eligible revisions first, preserve latest unless channel retention/deletion requires removal). Owner can disable/delete a channel and purge historical values.
- Schema evolution uses explicit version. Incompatible changes require a new version and widget compatibility check; never silently coerce. Validate both agent and connector output against a bounded JSON Schema subset; disallow remote schema refs, unbounded payloads and expensive regex evaluation. Start with simple object/array/string/number/boolean shapes.

Illustrative publication envelope (not an existing API response):

```json
{
  "channel_id": "ch_opaque",
  "revision": 17,
  "schema_version": 1,
  "observed_at": "2026-12-15T13:00:00Z",
  "published_at": "2026-12-15T13:02:00Z",
  "provenance": {"publisher": "Muse", "source": "Instagram daily summary"},
  "value": {"unread_count": 3, "highlights": ["One reply requested"]},
  "freshness": {"state": "fresh"}
}
```

## 5. Access model and secrets

Default deny. Reuse existing workspace participant identity; distinguish browser owner, registered MCP participant, connector runner and external client service account. Never reuse a participant's full-access token for an external widget.

| Principal | Default capabilities |
|---|---|
| Owner / authorized admin | Create channels/hubs, approve connector instances, configure grants, delete data, revoke access |
| MCP participant | Existing mailbox operations; no new data access until granted |
| Connector runner | Publish only to channels bound to its approved operation; no workspace-wide reads |
| External app or widget token | Read only specified hub/channel(s), no connector execution, mutation or mailbox access |

- Authorize every operation by workspace, principal, action, hub membership and active channel grant. A grant applies only to its exact hub/channel/action; broadening a hub's channel list does not automatically extend previously issued grants. When a channel belongs to more than one hub, access can come from any explicitly valid grant; removing a grant on one hub will not revoke a separate valid grant. Provide owner visibility into effective access and a global revoke option. Enforce the same policy for channel metadata, payload, history, artifacts and download issuance. Use hub + channel IDs in API paths/tools.
- Channel creation, credential handling and permission changes are owner-only in Phase 2a. Agents can propose configuration later through a separate review flow; instruction text or a hub read is not approval. Publish grants do not imply reads/history; reads do not imply publication. Revoking a principal or grant prevents new reads/publishes and revokes associated scoped credentials. Data already downloaded cannot be recalled.
- Store secrets separate from connector config, encrypted with a deployment-managed encryption key or external secret store; no secrets in channel values, logs, UI, MCP responses or exports. Require explicit stable key configuration before enabling stored connector credentials; fail closed if missing. Rotation/recovery procedure and backup guidance required before enabling connectors.
- Connector setup requires user-selected origin and exact approved read-only operation. Admin explicitly opts in to private network hosts (e.g. home Gitea); public endpoints block unsafe/private redirects, metadata endpoints and DNS rebinding; validate host/IP/port at connection and every redirect, prevent arbitrary publisher-provided URL fetching; avoid blind credential forwarding. Use HTTPS unless explicitly trusted local deployment.
- Treat fetched records and uploaded artifacts as untrusted data, not instructions. Render safe text; no raw HTML/script execution in native cards. No arbitrary HTTP tool exposed through hub. Validate media types and force download of active content.
- External tokens are scoped, expiring, hashed at rest and revocable. Store token in host credential storage, not URLs or browser JS; no long-lived secrets in query strings. For binary assets mint short-lived narrowly scoped URLs only after authorized channel/revision access, recheck access at redemption, avoid logging and caching. Do not publish permanent signed URLs into channel payloads.
- Apply per-principal/workspace rate, payload, history, storage and outbound request budgets. Audit configuration, grant, publication, revocation, and denied access without recording private content. Do not expose cross-workspace existence via differing error responses.

## 6. Stable MCP tools and HTTP surface (proposed)

Add a small stable set to the existing `/mcp` endpoint instead of registering tools for every connector or channel. Do not change current mailbox tool contracts.

| MCP tool | Inputs | Behavior |
|---|---|---|
| list_hubs | cursor?, limit? | Discover only hubs visible to caller, no secret/config data |
| list_channels | hub_id, cursor?, limit? | List permitted channels, metadata, freshness and allowed actions |
| get_channel | hub_id, channel_id, revision? | Return latest authorized snapshot, or explicit revision if history granted |
| list_channel_history | hub_id, channel_id, cursor?, limit? | Bounded history summaries, not all payloads |
| publish_channel | hub_id, channel_id, value, idempotency_key, observed_at?, source_refs? | Validate schema and grant; return revision ID/status; no reply required |
| get_channel_artifact_url | hub_id, channel_id, revision, artifact_id | Later: authorized private binary download (not model-context Base64 chunking) |

Default read limits 20, max 100; response bytes capped with explicit truncation/continuation. Use conditional reads for HTTP (`ETag`/304) and cursor pagination; no aggressive polling. Tools should instruct agents to choose relevant channels before reading, request only necessary data, reuse revision IDs, avoid repeated identical reads, and never claim a publication has activated a recipient. Do not invoke Tayori merely because user says "another chat".

Proposed REST counterparts for external consumers:
- `GET /api/hub/v1/hubs`
- `GET /api/hub/v1/hubs/{hub_id}/channels`
- `GET /api/hub/v1/hubs/{hub_id}/channels/{channel_id}/latest`
- `GET /api/hub/v1/hubs/{hub_id}/channels/{channel_id}/revisions`
- `POST /api/hub/v1/hubs/{hub_id}/channels/{channel_id}/publish` (only authorized publishing clients; separate from read-only feed clients)

Same business rules for MCP, HTTP and browser, no auth bypass path. Resolve principals from existing auth for MCP and explicitly scoped credentials for external HTTP. Keep admin config endpoints private to authenticated owner sessions with appropriate CSRF protection, separate from the agent data API. Error categories: unauthorized, not found/not visible, invalid schema, conflict, rate limit, temporary source unavailable. No internal stack traces or credentials.

## 7. Connector plugins and refresh

Start with a **built-in adapter registry** whose metadata is versioned and reviewable. A connector definition declares ID/version, config and supported auth shape, read-only operation IDs, input/output schemas, required permissions, projection and timeout limits. An instance references a pinned version plus its selected operation and secret. Do not let downloaded manifests supply arbitrary shell/Python/JS. For first adapter, implement a read-only Gitea PR-status operation and test it with mocked HTTP before an opt-in real instance. Future catalogs can publish definitions via Git repositories with signed/hashed versions and explicit installation approval; external executable runners require separate sandboxing, network/secret isolation and review.

A data channel binds to an operation + allowed parameters + field projection. Never expose the full raw API response by default. Polling jobs run independently of agent schedules; connector success updates freshness, failure backs off with jitter and capped retries. Use persisted leases with owner token/fencing, idempotency keys and bounded timeouts; restart recovery and concurrent workers cannot duplicate publication. Capture last-success and sanitized status. Support manual refresh by owner, then schedules; add authenticated webhooks later with signature/nonce replay checks. No automatic model calls in first slice; an optional transformation job is a distinct stage requiring authorization and an explicit AI invocation mechanism. Tayori cannot wake consumer assistants that do not support it.

## 8. Dashboard, widgets and artifact portability

Extend existing Nordic Blue frontend with a **Data Hub** section rather than mixing persistent feeds into Correspondence. Data Hub starts with channels (latest snapshot, freshness, publisher, version history), collection hubs (effective permissions), connectors (approved scope/health), and a simple dashboard card gallery. Keep configuration and status visible; no gratuitous technical jargon or filler. Owner can preview projected data before granting access. Widget configurations refer to a channel + compatible schema, never connector credential or arbitrary external request. Show empty/stale/error states and refresh time. Cards for summaries and PR status suffice to prove the model; later add table, chart, image, artifact and customizable layouts.

Artifacts are distinct from live data: immutable bytes or versioned declarative content. Preserve the current attachment API and storage semantics until a new artifact store is introduced. Channel artifact grants must be explicit and must **not** widen access to old correspondence attachments; either store a separately owned copy or use a separately authorized link with clear provenance. Use metadata + original-byte transfer and short-lived download links, not embedded base64. Treat HTML/JS as download-only initially; any future interactive renderer runs on an isolated origin with sandboxed capability restrictions, no ambient credentials, and explicit permission for network/API actions. Never load arbitrary provider iframe/HTML with Tayori session privileges.

External dashboard adapters consume scoped HTTP or MCP snapshots. Muse widgets and Claude artifacts are integration targets to investigate; provider-specific lifecycle support must be separately verified. The native Tayori dashboard has no provider dependency.

## 9. Deployment portability

Keep the current FastAPI, SQLite WAL and Docker Compose setup initially. Before implementing storage-heavy hub features, introduce small abstractions at boundaries (not a wholesale rewrite):
- repository / transactions and migration runner, initially SQLite;
- artifact/blob store, initially current persistence or local persistent storage after explicit migration, future R2/S3;
- credential provider, initially encrypted local config or environment injected secrets;
- refresh scheduler/lease store, initially persisted DB jobs run by service, later platform scheduler;
- authentication/identity resolver separating browser sign-in, MCP OAuth and external scoped token credentials.

Cloudflare target: evaluate Worker runtime + D1 + R2 + scheduled triggers/queues and managed secrets; verify Python/MCP SDK dependencies, streaming transport, OAuth/DCR, transactions, blob streaming, runtime/CPU limits and scheduled-job semantics. No claim of drop-in compatibility. Docker remains supported; Railway/Render or similar managed containers may be easier intermediate deployment templates. Future setup wizard must work with user-owned resources, local login or OIDC (e.g. Authentik, Google, GitHub where supported), never weakening independent MCP OAuth. Provide export/import of non-secret config, channel snapshots/history, artifacts and grants manifest; re-enter secrets and reauthorize on migration. Versioned, idempotent migrations and backup/restore tests are release gates.

## 10. Implementation plan and acceptance criteria

| Phase | Deliverable | Gate |
|---|---|---|
| 2a.0 | RFC review and baseline tests | Existing mailbox and OAuth regression suite passes; review access and retention decisions |
| 2a.1 | Workspace-scoped channels, revisions, grants, migration | Old DB safely upgrades; cross-workspace/publish-only/read-only/revoked tests |
| 2a.2 | MCP publication/read + hub HTTP endpoints | tools/list metadata verified; real agent-published scheduled summary and authorized read; retry idempotency; no polling/response expectation |
| 2a.3 | Data Hub admin screens and native summary widget | Owner can configure/revoke grant; fresh/stale/empty UI; no secret leakage |
| 2b.1 | Gitea read-only connector + scheduler | Test mocked and opt-in real PR; selected fields only; retry, restart, revocation and SSRF tests |
| 2b.2 | External feed token + native PR-status widget | Same exact projected data visible via authorized MCP & HTTP & dashboard; unauthorized reader denied; refresh without model calls |
| 2c | Artifact storage/publication and widget adapters | Original binary checksum, scoped download expiry/revocation, storage quotas, safe rendering; provider capability verification |
| 2d | Plugin catalog, extended scheduling and managed deployments | Version-pinned adapter definitions, external runner isolation if needed, Cloudflare spike and one-click setup validation |

Release testing: migration of real-format old SQLite fixture; normal request/reply, multi-agent and one-way mailbox lifecycle; existing native MCP file metadata and download security; MCP wire tests (including authenticated tools/list/call); tenant and hub isolation even with guessed IDs; separate overlapping grants and revocation; token expiry, idempotency/concurrent writes, bounded pagination/schema/size validation; stale snapshot/error behavior; scheduler retry/restart/fencing; malicious schema/text/URLs and artifact active-content tests; dashboard access parity, responsive display and backup/restore. CI builds existing Docker :edge only after tests pass. Test actual compatible MCP clients explicitly rather than assuming all hosts implement the same capabilities.

### Initial backlog (first PR only)

1. Add additive migration, repository methods and authorization policy for hubs, channels, grants and immutable revisions.
2. Keep feature behind an opt-in config flag until permission tests pass. Include migration, cross-workspace denied reads, publisher/read separation, revocation and idempotency tests.
3. Do not implement full connector registry, live widgets, storage migration or provider-specific auth until the first data-plane slice is working. Second PR provides stable MCP tools and real summary scenario.

## 11. Proposed decisions and open questions

Proposed decisions for review: manual owner-managed grants first; channel/hub separation; validated snapshots with bounded history; stable generic MCP tools instead of generated per-channel tools; built-in read-only Gitea adapter before externally executable plugins; retain all mailbox contracts. These are RFC proposals, not agreed implementation details.

Open questions before expanding scope:
- Should the first real demo use Muse -> Kumo Instagram summary as proposed, or another less sensitive source (e.g. synthetic or Gitea test data)? Start tests on synthetic data regardless.
- How much retained history do users need? Defaults above deliberately modest and configurable.
- Do we want distinct hubs for every agent, or shared purpose-based hubs with separate grants? Model supports both.
- Which external widget platform actually supports authenticated URLs, MCP reads, or a compatible export format? Investigate per provider before promising integration.
- Is a declarative artifact/widget schema sufficient for most use cases, or will isolated interactive apps be needed? Defer until data plane is proven.
- Is Cloudflare Workers viable with the pinned stack, or does a portable worker-specific adapter/runtime need to be implemented? Run a compatibility spike before committing to production deployment.

**Definition of success for Phase 2:** one owner-configured hub, one independently published agent summary and one read-only external source, both visible with explicit grants in Tayori and to an authorized MCP agent; one external scoped HTTP consumer; no automatic reply or model polling; all existing mailbox and file-transfer behavior preserved. 
