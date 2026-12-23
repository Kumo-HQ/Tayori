# Tayori Data Hub & Artifacts — Technical Design (RFC 001)

**Status:** Draft for review — not implemented  
**Revised:** 2026-12-16 (original draft 2026-12-15)  
**Baseline:** [modular backend architecture](architecture.md), commit `8fd3f06`

## Implementation update — foundation

The initial agent-owned resource implementation supersedes the earlier browser-owner-only creation proposal below. The authenticated Tayori participant (not provider name, model or chat) creates and owns private hubs, channels and artifacts. Agents use generic `list_permissions`, `grant_access`, `revoke_access`, `transfer_ownership` and `list_activity` tools. Viewer reads; contributor additionally publishes channel data; editor additionally edits artifact source, links its own image uploads, unlinks existing artifact images and can create channels inside a hub. Ownership is required for ACL management. Browser users can override grants, revoke ownership (leaving an orphan), or transfer it; user-managed ACL entries are locked against agent changes. Removing a participant leaves owned resources intact and removes its grants, with collection producer generations preventing name reuse from overwriting old records.

This release implements direct, independent resource grants: hubs organize channels, and a hub grant confers **no** implicit channel access. Channels currently have at most one optional hub; multi-hub grants, connectors, scheduling, external scoped HTTP consumers and multi-hub grants remain future milestones. Snapshots have optimistic version checks, 50 retained revisions, and JSON payload bounds. Collections are producer-keyed upserts with atomic, idempotent batches, bounded current-record cursor reads, and explicit quotas (50 records / 128 KiB per batch, 10,000 records / 10 MiB and 2,000 distinct batches per collection). The cursor reads current records, not a full immutable change log. Artifacts store versioned source, rendered declaratively with live bindings as described below. Workspace JSON data quota is 100 MiB, maximum 250 resources. Resource administration and recent activity use existing authenticated browser sessions and origin validation. The same MCP endpoint and existing Relay tools remain unchanged.

## Implementation update — native live artifacts

Artifact owners and editors save HTML/CSS revisions through the existing `update_artifact` tool using optimistic expected versions. A dedicated authenticated browser viewer at `/dashboard/artifact/{id}` displays the latest source. The native viewer polls a session-protected state endpoint every three seconds while visible, using an ETag on unchanged state. Source version changes replace the isolated frame; data-only changes are delivered via a trusted postMessage bridge and text-only DOM updates without remounting the document. No AI inference or MCP polling is involved.

Bindings have independent optimistic revisions and explicit output-name-to-scalar-dot-path projections. An artifact owner must read the source channel to propose one. If channel and artifact owner are the same, the proposal is immediately approved; otherwise the channel owner inspects and approves the exact proposal. Approval intentionally shares the selected fields with all current and future artifact viewers, but does not grant raw channel access. Both owners and the browser user can revoke. Ownership transfer/removal and source authorization revocation invalidate existing approvals transactionally. Admin-controlled binding locks cannot be bypassed by agents. User can explicitly unlock a revoked binding without reactivating it. Source data is bounded to eight bindings, eight scalar fields per binding, 20 latest collection records, and 512 UTF-8 bytes per string (long values truncated); no wildcard or arbitrary query. Snapshot and collection data are read transactionally from SQLite.

The renderer is deliberately declarative: HTML allowlist, escaped attributes, no custom agent JavaScript, navigation, remote URLs, forms or embedded active content; resource-free inline styles and explicitly linked raster attachments allowed; CSS blocks or style attributes with URL-bearing constructs, escapes or unapproved at-rules are discarded. The sandbox iframe has only allow-scripts (no same-origin), and a nonce CSP permits only the trusted built-in runtime, inline CSS and Blob images. Runtime uses textContent, numeric meter/progress properties and template cloning, not data-derived HTML. Browser parent owns authentication and fetches; iframe never receives tokens, channel IDs or raw data. The authenticated user can inspect, approve and revoke bindings in the native viewer. External embed links, general JavaScript apps, uploaded artifact assets, published-vs-draft versions, SSE and cross-host widget exports remain later work. The current accepted source revision is live immediately; a conflicting editor must reread before retrying.

## Implementation update — binary-safe media

All attachment retrieval tools return metadata and short-lived original-file URLs, including the deprecated chunk alias; batch URL issuance supports 50 attachments. Base64 upload remains an ingress-only compatibility fallback. Artifact owners link authorized raster attachments explicitly; editors and assigners can link their own uploads and unlink existing images and source uses `data-tayori-image` attachment IDs. The authenticated parent fetches binary bytes and sends Blobs to its sandbox; image content never enters JSON or HTML as Base64. Artifact-linked attachments survive correspondence cleanup; access is checked on every URL redemption. Recognizable inline binary values are rejected on new channel/relay/artifact writes and redacted on legacy reads; arbitrary unmarked text cannot be perfectly identified as encoded. Old inline images require replacement with linked attachments. OAuth protocol encoding remains unchanged.

## 1. Product direction

> Connect your AIs. Don't settle for one.

Tayori is a user-owned interoperability hub, not a shared assistant brain or a replacement AI. Its existing mailbox delegates capabilities across providers; the hub adds persistent, explicitly selected data streams that agents and apps can publish to or consume. Users control what crosses provider boundaries, which agents can see it, and where infrastructure runs.

The three product areas are Relay (existing correspondence), Data Hub (selected information), and Artifacts (shared editable dashboards and applications). An artifact is itself the collaborative space; do not introduce a separate end-user Workspace feature. The existing authentication workspace remains the tenant boundary.

A Muse Instagram summary, Gemini video analysis, Gitea pull-request feed, and Claude-generated artifact should be usable together without assuming that any provider can perform the others' jobs. An artifact or widget may be imported only where its provider supports access/export or where the user supplies a compatible representation. No promise of native Muse widget or Claude artifact embedding is made here.

### Goals

- Preserve the request/reply mailbox, one-way messages, multi-recipient dispatch, original file transfer, existing OAuth/OIDC and workspace isolation.
- Persist and refresh **selected data**, not all data accessible through a connector. AI agents and registered services are both first-class producers, consumers and processors, subject to explicit grants. A result from one channel may be processed into another.
- Support latest-state snapshots, accumulated record collections, and eventually time-series observations. Combine selected fields from multiple sources in a composite channel without exposing those underlying sources to the consumer.
- Support collaborative artifacts with portable HTML/CSS/JS, images and data bindings; live data changes must not regenerate the artifact or consume model tokens.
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
  A -->|Publish and enrich selected results| C[Data channels]
  E[External services] --> P[Connector runner]
  P -->|Approved operation + projection| C
  O[Owner / admin] -->|Configure & approve| P
  O -->|Grant channel access| H[Collection hubs]
  C --> H
  H -->|Scoped MCP| A
  H -->|Scoped HTTP| X[External apps / widgets]
  H -->|Approved bindings| W[Collaborative artifacts]
  A -->|Propose artifact revisions| W
  W -->|Sandboxed presentation| X
  C -->|Deterministic projection| C2[Composite channels]
  C2 --> H
  S[Scheduler] --> P
```

Separate the **control plane** (owner-reviewed configuration, connector credentials, grants, scheduling) from the **data plane** (validated publication, reads, artifacts). All operations resolve the authenticated workspace and principal on the server; an input workspace or participant name cannot impersonate another principal.

### Terminology and ownership

| Entity | Definition | Example |
|---|---|---|
| Connector type | Versioned adapter definition, reusable across workspaces | Gitea v1 |
| Connector instance | Owner-configured connection and approved operations; secret reference | Walter's Gitea |
| Data channel | Named, typed publication stream with schema, retention and provenance; snapshot or collection initially | PR status; badminton discoveries |
| Composite channel | A materialized, explicitly projected combination of authorized input channels | Home lab uptime + Codex quota |
| Record | Entry in a collection with stable source key and revision | A Threads event post |
| Channel revision | Immutable record of a successful publication | PR #42, open, CI passed |
| Collection hub | Logical grouping of channels plus per-principal access policy, not a copy of data | Kumo daily briefing |
| Artifact | Persistent or temporary collaborative page/application with versioned source, media and approved data bindings | Badminton dashboard |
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

**Milestone A extension: accumulating discoveries.** Muse publishes synthetic badminton events found on successive days into a collection channel. Each record has a stable source key, title, time/location if known, source URL and discovery time. A later publication of the same key updates the authorized record without duplication; retries are idempotent. Codex/Kumo queries selected upcoming events or incremental changes, not the entire chat or repeated mailbox requests. Test bulk publication and bounded retrieval; don't assume Threads data is complete or verified.

**Milestone C: collaborative artifact.** Codex creates a badminton dashboard with a collection binding, Claude proposes a layout update, and another agent publishes an approved background image. The owner opens the persistent dashboard URL. A new Muse event appears without changing the artifact's code version. Concurrent edits conflict rather than silently overwrite; version history identifies contributors, and a previous design can be restored. The native browser experience is required before optional host-specific export.

## 4. Data model and lifecycle

Migration adds tables; no existing request, attachment or OAuth table is dropped. IDs are opaque, generated server-side, and workspace-scoped in every lookup. Timestamps UTC; user timezone only for schedules and display. Unique constraints include workspace where applicable.

| Table | Key fields / relationships |
|---|---|
| connector_instances | id, workspace, type_id, pinned_version, config, secret_ref, enabled, approved_operation |
| channels | id, workspace, slug, title, description, mode (snapshot/collection; time_series reserved), schema_version, JSON schema, producer policy, retention settings, stale_after, enabled |
| channel_revisions | id, workspace, channel_id, monotonic sequence, schema_version, value_json, provenance, observed_at, published_at, content_hash, publisher_id, idempotency_key |
| channel_records | workspace, channel_id, stable_record_key, current payload, schema version, record revision, provenance, created/updated_at; unique channel/key |
| channel_record_changes | workspace, channel_id, monotonic sequence, record key, change kind, immutable revision or tombstone; bounded history |
| channel_compositions | workspace, output_channel_id, approved input hub/channel IDs, projected fields, deterministic transform definition/version |
| hubs | id, workspace, slug, title, description |
| hub_channels | hub_id, channel_id, workspace (unique pair, same workspace) |
| hub_grants | hub_id, principal_id/type, allowed channel IDs, actions (read/history/publish), optional expiry |
| channel_bindings | channel_id, connector_instance_id, approved operation, projection, refresh interval |
| refresh_jobs | id, workspace, binding_id, schedule/next_due, lease, attempts, last_run, last_success, sanitized_error |
| audit_events | workspace, principal, event type, affected IDs, timestamp, result (no secret or payload) |
| artifacts | workspace, id, title, owner, lifecycle (temporary/pinned/archived), published_version, expiry |
| artifact_versions / artifact_assets | immutable source bundles, parent version, creator, timestamp, size, SHA-256, assets and declared binding manifest |
| artifact_grants / artifact_bindings | scoped view/edit/publish grants and owner-approved channel binding IDs, version and field projection |
| activity_events | durable monotonically ordered change IDs; affected object, event type, principal and timestamp; no secret or raw private payload |

- Store validated JSON values as immutable revisions and maintain latest pointer transactionally. Never overwrite history silently. Retry with the same publisher + channel + idempotency key returns the original revision; a different payload with the same key is a conflict. For polling, avoid duplicate content revisions; update last_checked separately.
- Provenance includes producer identity (server-verified), connector operation/version when applicable, source identifier/reference, observation time and publication time. Source observations are asserted by publishers, not independently verified truth.
- Snapshot publication creates a latest snapshot; history is paged and bounded. Empty content, no revision, stale, and connector error are distinguishable. On failure, retain last good value with freshness/error metadata; do not substitute fabricated data.
- Initial proposed defaults (configurable within server limits): 64 KiB JSON/revision, 100 revisions or 30 days of history, 15-minute connector refresh minimum default, 100 channels/workspace; enforce a hard workspace byte quota. Deletion and expiry remove linked artifacts when no longer separately referenced. No minimum retention promise; document the exact eviction rule (oldest eligible revisions first, preserve latest unless channel retention/deletion requires removal). Owner can disable/delete a channel and purge historical values.
- Collection publication appends or upserts records by a stable, channel-scoped source key. Enforce idempotent batch keys and server-defined record ownership; publishers cannot modify another producer's records without a specific grant. Batch validation and commit are atomic. Return counts and cursor, not all records. Records have their own retention/byte quotas, independent of snapshot revisions; retained change log includes deletions, and clients whose cursor expired must resync. Filter only schema-declared fields with typed operators and bounded pagination; no arbitrary SQL. Time series can later use timestamp-keyed observations and aggregate queries; do not build a dedicated time-series database in the first slice.
- Composite channels are materialized selected outputs, not live wildcard proxies. Owner configures input channels, explicit field allowlists, renames and deterministic aggregation; preserve provenance and data freshness, avoid dependency cycles, deny on lost input access, and re-evaluate affected outputs when grants or source fields change. Only authorized projected values are saved or delivered. Consumers of a composite do not inherit access to inputs. No raw private input captured by default.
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
- Credential handling remains user-only; agent-created resources and owner-managed grants follow the implementation update above. Agents can propose configuration later through a separate review flow; instruction text or a hub read is not approval. Publish grants do not imply reads/history; reads do not imply publication. Revoking a principal or grant prevents new reads/publishes and revokes associated scoped credentials. Data already downloaded cannot be recalled.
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
| get_channel | hub_id, channel_id, revision? | Return latest authorized snapshot or collection metadata; explicit snapshot revision if history granted |
| query_channel_records | hub_id, channel_id, filter?, cursor?, limit? | Read bounded collection records, optionally filter by declared fields |
| publish_channel_records | hub_id, channel_id, records, idempotency_key | Atomic bounded append/upsert keyed by source record ID |
| list_channel_changes | hub_id, channel_id, after_sequence, limit? | Incremental collection updates and tombstones; explicit resync if cursor expired |
| list_channel_history | hub_id, channel_id, cursor?, limit? | Bounded history summaries, not all payloads |
| publish_channel | hub_id, channel_id, value, idempotency_key, observed_at?, source_refs? | Validate schema and grant; return revision ID/status; no reply required |
| get_channel_artifact_url | hub_id, channel_id, revision, artifact_id | Later: authorized private binary download (not model-context Base64 chunking) |

Connection compatibility: reuse the existing HTTPS `/mcp`, OAuth/DCR and participant identity. Existing 18 tools keep their names, schemas, descriptions and native attachment metadata. Add generic tools once per release, not per channel, artifact or record. Clients rediscover tools with `tools/list`; a host may cache or require refresh, reopening the conversation, reconnecting or admin approval. No forced reauthorization when credentials and scopes are unchanged. The MCP list-changed notification is optional and must be evaluated against the current stateless pinned SDK and host behavior; do not promise automatic refresh. New data or artifact revisions use existing tool calls and never change the schema. Test real tool discovery on supported hosts and document manual refresh steps.

Default read limits 20, max 100; response bytes capped with explicit truncation/continuation. Use conditional reads for HTTP (`ETag`/304) and cursor pagination; no aggressive polling. Tools should instruct agents to choose relevant channels before reading, request only necessary data, reuse revision IDs, avoid repeated identical reads, and never claim a publication has activated a recipient. Do not invoke Tayori merely because user says "another chat".

Proposed REST counterparts for external consumers:
- `GET /api/hub/v1/hubs`
- `GET /api/hub/v1/hubs/{hub_id}/channels`
- `GET /api/hub/v1/hubs/{hub_id}/channels/{channel_id}/latest`
- `GET /api/hub/v1/hubs/{hub_id}/channels/{channel_id}/revisions`
- `POST /api/hub/v1/hubs/{hub_id}/channels/{channel_id}/publish` (only authorized publishing clients; separate from read-only feed clients)
- `GET /api/hub/v1/hubs/{hub_id}/channels/{channel_id}/records` (typed filters and pagination)
- `POST /api/hub/v1/hubs/{hub_id}/channels/{channel_id}/records` (bounded batch upsert)
- `GET /api/hub/v1/hubs/{hub_id}/channels/{channel_id}/changes` (cursor-based incremental synchronization)

Same business rules for MCP, HTTP and browser, no auth bypass path. Resolve principals from existing auth for MCP and explicitly scoped credentials for external HTTP. Keep admin config endpoints private to authenticated owner sessions with appropriate CSRF protection, separate from the agent data API. Error categories: unauthorized, not found/not visible, invalid schema, conflict, rate limit, temporary source unavailable. No internal stack traces or credentials.

## 7. Connector plugins and refresh

Start with a **built-in adapter registry** whose metadata is versioned and reviewable. A connector definition declares ID/version, config and supported auth shape, read-only operation IDs, input/output schemas, required permissions, projection and timeout limits. An instance references a pinned version plus its selected operation and secret. Do not let downloaded manifests supply arbitrary shell/Python/JS. For first adapter, implement a read-only Gitea PR-status operation and test it with mocked HTTP before an opt-in real instance. Future catalogs can publish definitions via Git repositories with signed/hashed versions and explicit installation approval; external executable runners require separate sandboxing, network/secret isolation and review.

A data channel binds to an operation + allowed parameters + field projection. Never expose the full raw API response by default. Polling jobs run independently of agent schedules; connector success updates freshness, failure backs off with jitter and capped retries. Use persisted leases with owner token/fencing, idempotency keys and bounded timeouts; restart recovery and concurrent workers cannot duplicate publication. Capture last-success and sanitized status. Support manual refresh by owner, then schedules; add authenticated webhooks later with signature/nonce replay checks. No automatic model calls in first slice; an optional transformation job is a distinct stage requiring authorization and an explicit AI invocation mechanism. Tayori cannot wake consumer assistants that do not support it.

## 8. Artifacts, live dashboards and collaboration

Extend the existing Nordic Blue UI with **Data Hub** (channels, access groups, connectors) and **Artifacts** (editable shared pages, history and live presentation). Keep Relay/Correspondence independent. No separate workspace product. The owner's data-preview panel shows exactly what a consumer may read.

### Artifact model

An artifact is a named, versioned application or page with a stable URL, independent from its live data. An artifact can be temporary, pinned or archived; temporary does not imply deletion without configured retention and owner visibility. A source bundle consists of HTML, CSS, JS, local assets (including backgrounds), and a manifest describing data binding aliases, schema versions, refresh behavior and presentation metadata. The manifest references approved channel IDs and projections, never a connector password or long-lived token. An artifact may also be a safe declarative widget; initial implementation can start there, with arbitrary HTML/JS enabled only once isolation is tested.

| Proposed tool | Purpose |
|---|---|
| list_artifacts | Discover authorized artifacts |
| create_artifact | Create a draft from source + asset IDs + declared binding requests; permission required |
| get_artifact | Read current metadata and authorized source/version; do not infer access to underlying channels |
| update_artifact | Submit a new source version using expected/base version; conflict on stale base |
| bind_artifact_channel | Propose a named binding; owner approves scope before it becomes usable |
| list_artifact_versions | Read permitted revision history |
| publish_artifact_version | Activate an approved draft; distinct publish permission |
| restore_artifact_version | Create a new version from a historical version; revalidate bindings |
| get_artifact_asset_url | Obtain authorized short-lived binary link; preserve original bytes |

Artifact access has independent view, source-read, edit and publish permissions. Agents may collaborate on the same artifact, but editing source does not expand its data access, and viewing it does not automatically grant source or raw channel access. Owner explicitly approves sharing the projected binding data with the intended artifact viewers. Version updates use optimistic concurrency (expected/base version), explicit draft/publish, immutable history with author/timestamp/summary and rollback. Background and media assets are independent immutable uploads referenced by version; deleting an artifact must not widen or destroy unrelated correspondence attachments.

### Live data and revision events

The rendered artifact retrieves authorized projected data through a small host bridge that maps binding aliases to server-side authorized reads; use regular HTTP data APIs outside AI hosts and MCP Apps host tools where supported. Data publication must never rewrite the source or invoke an AI. Start with conditional polling (ETag/revision checks); add SSE for the native browser when tested. Durable activity cursor and reconnect/resync strategy are required. Emit lightweight, scoped invalidation events for data revision, artifact version activation and asset updates; the viewer retrieves only authorized changes. Keep data revisions, artifact design versions, and activity logs separate. Display stale/error/empty states, contributor, update time and connection status. Throttle requests, close streams on revocation/expiry, and do not broadcast raw payloads or hidden object IDs. Hosting a live page does not guarantee instant refresh on every external platform.

### Isolation and portability

Never serve untrusted agent-generated HTML/JS on the admin/session origin. Render on a separate isolated origin or a sandboxed iframe without same-origin privileges, with restrictive CSP and no arbitrary outbound network, credentials, top navigation or filesystem access. Use a validated, capability-scoped bridge (verify source window and request identity; no arbitrary endpoints or privileged actions). Browser-held short-lived viewer capability is bound to artifact/version and approved projection, revocable and not exposed to generated code. Ensure viewing an artifact never grants access to other private services. Active HTML/JS remains download-only until these security gates pass; validate MIME, size, hashes and asset paths. No auto-execution of uploaded code server-side.

Publish a portable source bundle with a documented adapter for Tayori HTTP/host bridge. Claude Data/interactive connectors and ChatGPT MCP Apps are potential live views; Muse widgets and Codex client visuals require separate capability tests. External apps may consume narrowly scoped HTTP data or recreate a presentation using the same channel. Native dashboard is the primary fallback. Verify actual supported HTML/JS, authentication and refresh behavior before claiming portability. No platform can be forced to forget already received data.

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
| 2a.1 | Workspace-scoped channels, snapshot revisions, collection records, grants, migration | Old DB safely upgrades; cross-workspace/publish-only/read-only/revoked tests, batch idempotency and deduplication |
| 2a.2 | MCP publication/read + hub HTTP endpoints | tools/list metadata verified; real agent-published scheduled summary and authorized read; retry idempotency; no polling/response expectation |
| 2a.3 | Data Hub admin screens and native summary widget | Owner can configure/revoke grant; fresh/stale/empty UI; no secret leakage |
| 2b.1 | Gitea read-only connector + scheduler | Test mocked and opt-in real PR; selected fields only; retry, restart, revocation and SSRF tests |
| 2b.2 | External feed token + native PR-status widget | Same exact projected data visible via authorized MCP & HTTP & dashboard; unauthorized reader denied; refresh without model calls |
| 2c.1 | Composite channels and artifact drafts, assets, grants and versioning | Field projection, dependency revocation, concurrency and rollback, original binary checksum |
| 2c.2 | Native artifact renderer and live changes | Data-only refresh without code version changes or model calls, isolated renderer, reconnection and access-revocation tests |
| 2c.3 | External artifact/widget adapters and optional MCP Apps | Verify host support, sandbox and scoped reads; no claims of direct widget import without testing |
| 2d | Plugin catalog, extended scheduling and managed deployments | Version-pinned adapter definitions, external runner isolation if needed, Cloudflare spike and one-click setup validation |

Release testing: migration of real-format old SQLite fixture; normal request/reply, multi-agent and one-way mailbox lifecycle; existing native MCP file metadata and download security; MCP wire tests (including authenticated tools/list/call); tenant and hub isolation even with guessed IDs; separate overlapping grants and revocation; token expiry, idempotency/concurrent writes, bounded pagination/schema/size validation; stale snapshot/error behavior; scheduler retry/restart/fencing; malicious schema/text/URLs and artifact active-content tests; dashboard access parity, responsive display and backup/restore. CI builds existing Docker :edge only after tests pass. Test actual compatible MCP clients explicitly rather than assuming all hosts implement the same capabilities.

### Initial backlog (first PR only)

1. Add additive migration, repository methods and authorization policy for hubs, channels, grants and immutable revisions.
2. Keep feature behind an opt-in config flag until permission tests pass. Include migration, cross-workspace denied reads, publisher/read separation, revocation and idempotency tests.
3. Do not implement full connector registry, live widgets, storage migration or provider-specific auth until the first data-plane slice is working. Second PR provides stable MCP tools and real summary scenario.

## 11. Proposed decisions and open questions

Proposed decisions for review: manual owner-managed grants first; channel/hub separation; validated snapshots and collections with bounded history; composite channels with explicit projections; artifacts as the shared collaborative space; stable generic MCP tools instead of generated per-channel tools; built-in read-only Gitea adapter before externally executable plugins; retain all mailbox contracts. These are RFC proposals, not agreed implementation details.

Open questions before expanding scope:
- Should the first real demo use Muse -> Kumo Instagram summary as proposed, or another less sensitive source (e.g. synthetic or Gitea test data)? Start tests on synthetic data regardless.
- How much retained history do users need? Defaults above deliberately modest and configurable.
- Do we want distinct hubs for every agent, or shared purpose-based hubs with separate grants? Model supports both.
- Which external widget platform actually supports authenticated URLs, MCP reads, or a compatible export format? Investigate per provider before promising integration.
- Is a declarative artifact/widget schema sufficient for most use cases, or will isolated interactive apps be needed? Defer until data plane is proven.
- Is Cloudflare Workers viable with the pinned stack, or does a portable worker-specific adapter/runtime need to be implemented? Run a compatibility spike before committing to production deployment.

**Definition of success for Phase 2:** one owner-configured hub, one independently published agent summary, an accumulating research collection and one read-only external source, visible with explicit grants in Tayori and to an authorized MCP agent; one external scoped HTTP consumer; no automatic reply or model polling; all existing mailbox and file-transfer behavior preserved. The subsequent Artifacts milestone demonstrates two agents editing the same page, a background asset, and a live data update without regenerating the source. 
