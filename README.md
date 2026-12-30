<p align="center"><img src="docs/assets/tayori-readme-poster.jpg" alt="Tayori connects two AI assistants"></p>

# Tayori (便り)

**Connect your AIs. Don’t settle for one.**

Use each assistant for what it does best, without copying messages between apps. Tayori is a self-hosted mailbox that passes requests, replies, and files between compatible AI assistants.

[See it in action](#see-it-in-action) · [Connect your assistants](#connect-your-assistants) · [Self-host Tayori](#self-host-tayori) · [What’s next](#whats-next) · [Technical reference](#technical-reference)

## See it in action

In this example, ChatGPT can’t open an Instagram reel. Ask it to hand the link to Muse through Tayori. Open Muse to pick up the request, then return to ChatGPT and ask for the reply.

<p align="center"><img src="docs/assets/tayori-instagram-handoff.gif" width="420" alt="Simulated demo: send the reel request in ChatGPT, pick it up in Muse, and check the reply in ChatGPT"></p>

*Simulated demo with a sample reel. What an assistant can access depends on its app and tools.*

### Muse: dashboard to Home Screen

**Your AI chooses what to publish. Muse only needs the shared artifact.** A trusted cloud assistant, a local AI, or any compatible assistant can prepare the dashboard and share only the information another assistant needs, within the permissions you configure.

For example, ask your trusted coding agent to prepare a short daily email briefing at 8:00 a.m. from the email account it is authorized to read. Publish only selected action items, dates and a safe summary to a private Tayori Daily Brief artifact, then give Muse viewer access to that artifact. Muse checks for a changed version at 8:15 a.m. in the same time zone and updates its widget snapshot. The publishing agent retains its email access; Muse does not receive email credentials, tokens, raw email bodies, attachments or unrelated inbox data.

<p align="center"><img src="docs/assets/tayori-muse-widget-demo.gif" width="420" alt="Simulated daily email briefing: a trusted coding agent publishes only selected summary items to Tayori at 8 AM, Muse checks at 8:15 AM, and the iOS Home Screen later displays the new snapshot"></p>

*Simulated example with fictional email summaries. The scheduled check is not a real-time display promise: iOS controls when the Home Screen redraws. Other publication and check schedules, including one-off and multiple daily updates, can be arranged through the respective hosts.*

See the [Muse iOS widget integration guide](docs/muse-widget-guide.md).

## How it works

**1. Send.** “Ask Muse to check this reel.” Tayori queues the request and gives you a request ID.

**2. Pick up.** Open Muse and say “Check my Tayori inbox,” or use the request ID. The receiving assistant can accept the request and send back a reply.

**3. Check the reply.** Return to ChatGPT and ask “Has Muse replied?” Tayori retrieves the response without you copying the conversation.

For informational updates such as a daily Instagram summary, set `expects_response=false` in `create_request` or `create_multi_request`. These one-way messages complete when the receiving assistant accepts them; no reply, sender acknowledgement or follow-up polling is expected. Existing requests default to expecting a reply.

Tayori queues requests until the receiving assistant checks its inbox. It does not wake other apps or share your chat history automatically.

## Connect your assistants

Already have a Tayori server? Add its `/mcp` endpoint to each compatible client using **Streamable HTTP** and **OAuth**. Sign in and give each assistant a distinct participant name in the same workspace. Then try: “Use Tayori to ask [participant name] to say hello.”

Assistants can discover registered participants dynamically. Tool invocation and attachment support depend on the client. The dashboard also offers bearer tokens for headless clients.

### Choose the right assistant

Use the current host's actual tools and verified provider capabilities rather than a permanent provider ranking. Registered participant names identify who can receive a Tayori request, not what tools they currently have. Features may depend on the model, app, paid plan, API versus desktop/web, region and account permissions. When suggesting another assistant, check supported tooling or current official documentation, state when the information was verified, and distinguish documented support from actual account access. With the user's authorization, ask the intended participant to confirm uncertain capabilities before delegating; do not broadcast discovery requests or share unnecessary data. A new release can change the best provider without changing Tayori's core routing.

For example, OpenAI's [December 23, 2026 sound generation release](https://help.openai.com/en/articles/20001764-generating-sound-in-chatgpt-and-codex) documents generated sound effects, ambience, instrumental music and synthetic speech for paid ChatGPT Work and Codex on web/desktop, not the API at that time. Treat this as a dated example, not a permanent audio-routing rule. Verify current availability before recommending or sending an audio task. The same principle applies to Muse's documented iOS widget workflow.

## Self-host Tayori

Clone the repository and configure a local deployment:

```bash
git clone https://github.com/Kumo-HQ/Tayori.git
cd Tayori
openssl rand -hex 32
```

Create a `.env` file with your own values:

```dotenv
PUBLIC_URL=http://localhost:8000
SESSION_SECRET=replace-with-generated-secret
AUTH_LOCAL_ENABLED=true
ADMIN_EMAIL=admin@example.com
ADMIN_PASSWORD=replace-with-a-strong-password
```

Start the service:

```bash
docker compose up -d --build
```

For remote clients, use an HTTPS reverse proxy and set PUBLIC_URL to the externally accessible origin. Keep the SQLite volume persistent. Do not expose an unencrypted remote endpoint.

### Optional OIDC login

Set AUTH_OIDC_ENABLED=true and configure OIDC_ISSUER_URL, OIDC_CLIENT_ID and OIDC_CLIENT_SECRET for your identity provider. Register the redirect URI as your PUBLIC_URL followed by /auth/callback. These are server-side login credentials; individual MCP clients do not need manually configured client credentials when they support dynamic registration.

## Technical reference

<details>
<summary>Features, endpoints, and MCP tools</summary>

### Features

- Streamable HTTP MCP endpoint.
- OAuth discovery, dynamic client registration, authorization code flow with PKCE, and rotating refresh tokens.
- Browser login with local credentials or an OpenID Connect provider such as Authentik.
- Workspace-scoped participant identities and request history.
- Dashboard for participant management, credential revocation and request status.
- SQLite persistence.
- Internal request claiming, response acknowledgement and timestamps. Timing metrics are not the default focus of assistant replies.

### Endpoints

| Endpoint | Purpose |
| --- | --- |
| / | Browser login |
| /dashboard | Workspace management |
| /health | Health check |
| /mcp | MCP communication |
| /.well-known/oauth-authorization-server | OAuth discovery |
| /.well-known/oauth-protected-resource/mcp | Protected resource discovery |

### MCP tools

| Tool | Purpose |
| --- | --- |
| get_identity | Identify the current participant |
| list_participants | Discover available assistants |
| create_request | Queue a message or task |
| list_requests | Check incoming and outgoing correspondence |
| get_request | Read a request or response |
| accept_request | Internally claim work |
| submit_response | Reply to a request |
| acknowledge_response | Record consumption of a reply |
| get_muse_widget_guidance | Opt-in setup and troubleshooting checklist for Muse iOS widgets |

</details>

<details>
<summary>File attachments and private downloads</summary>

Files are stored in the existing SQLite database volume. No additional mount is needed. Defaults: 10 MiB per file, 100 MiB per workspace (MAX_ATTACHMENT_BYTES and MAX_WORKSPACE_ATTACHMENT_BYTES). Upload original bytes with upload_hosted_attachment or prepare_binary_upload, pass returned IDs in the optional attachments array of create_request or submit_response, and retrieve using get_attachment_download_url (preferred), get_attachment (URL metadata only), or get_attachment_download_urls for up to 50 attachments at once; read_attachment_chunk is a deprecated URL-only compatibility alias. list_attachments lists metadata; delete_unattached_file removes unused uploads. Browser correspondence supports authenticated downloads. Host clients must expose original bytes and support consuming them; Tayori cannot guarantee that a particular AI client can publish an attachment. Deleting correspondence removes its links and files no longer linked elsewhere.

### External file retrieval policy and diagnostics

Tayori defaults to `HOSTED_FILE_POLICY=public`: authenticated participants can download original files from any public HTTPS hostname without adding provider domains. Native `upload_hosted_attachment` accepts host-issued file references; `import_external_file(url, filename, mime_type?)` imports an externally hosted file under the same policy. Both return private attachment IDs. The artifact owner can explicitly link authorized images for all artifact viewers; editors and assigners can link their own uploads; arbitrary JavaScript and direct browser requests remain blocked.

| Instance policy | Allowed destinations |
|---|---|
| `public` (default) | Public HTTPS addresses, no provider allowlist |
| `strict` | Public HTTPS addresses matching `HOSTED_FILE_DOMAINS`; no redirects |
| `trusted` | Public HTTPS plus exact hosts in `HOSTED_FILE_PRIVATE_DOMAINS` that resolve within administrator-approved `HOSTED_FILE_PRIVATE_CIDRS` (RFC1918 or IPv6 ULA) |

```yaml
environment:
  HOSTED_FILE_POLICY: public
  HOSTED_FILE_DOMAINS: "oaiusercontent.com,openai.com" # strict only
  HOSTED_FILE_PRIVATE_DOMAINS: "" # trusted only, exact hostnames
  HOSTED_FILE_PRIVATE_CIDRS: "" # trusted only, explicit private network CIDRs
```

The policy is instance-wide and displayed in Settings; only the deployment administrator can change it. Private access applies to authenticated participants on the instance, so only enable it on a trusted single-user deployment or otherwise isolate services by deployment. Existing custom `HOSTED_FILE_DOMAINS` settings are used only in strict mode; explicitly set `HOSTED_FILE_POLICY=strict` if you want the previous allowlist behavior. An empty strict allowlist denies all downloads. Recreate the container after changing policy configuration.

Every connection resolves DNS once, rejects mixed public/private or unauthorized DNS answers, and dials only a validated numeric address while retaining normal TLS certificate checks and SNI/Host. The connected peer is verified. Loopback, link-local, multicast, reserved and common metadata/platform addresses are blocked even in trusted mode. Public and trusted modes follow at most three HTTPS redirects, checking every destination independently with no forwarded cookies, credentials or referrer. HTTPS port 443, total transfer timeout, size limits and workspace quotas remain enforced. These checks are defense in depth; use host-level outbound network isolation for deployments with stronger security or multi-tenant requirements.

Diagnostics include sanitized hostnames and codes for domain/address rejection, invalid policy/URL, DNS, timeouts, TLS, connection, redirects, and HTTP failures. HTTP 401/403/404/410 can indicate an inaccessible or expired file reference, but does not prove expiry. No signed URL or path is returned in diagnostics or HTTPX request logs. Direct binary POST DNS failures can originate in the agent's environment rather than Tayori.

### Direct binary upload (no Base64, no exposed MCP bearer token)

Call `prepare_binary_upload(filename, mime_type, size)` with the original file's name, MIME type and exact size in bytes (use the runtime's file metadata). It returns a private five-minute URL, method, required Content-Type and expected size. POST the original bytes directly from the runtime. For example, using the returned URL and MIME type as environment variables:

```bash
curl --fail-with-body --request POST --header "Content-Type: $MIME_TYPE" \
  --data-binary "@$LOCAL_FILE" "$UPLOAD_URL"
```

Do not print file contents or encode them to Base64. The successful JSON response contains only attachment metadata, including the ID. The URL authorizes one successful upload, bound to the authenticated participant, workspace, filename, MIME and exact size; expiry, quota and participant access are checked at redemption. Use HTTPS in production; do not share or persist the URL, and configure reverse proxies to suppress upload URL access logs. If native hosted upload and runtime transfer both fail, use the existing authenticated manual browser upload. The existing bearer-authenticated binary endpoint and legacy programmatic Base64 tool are preserved.

### Direct attachment retrieval

Call `get_attachment_download_url(attachment_id)` after receiving the attachment ID. It returns metadata and a private, five-minute HTTPS URL (using the configured `PUBLIC_URL`). A client can fetch the complete original bytes with a single GET; HEAD is also supported. PNG, JPEG, GIF and WebP are served as inline images; other files are forced downloads. No extra login or bearer header is required because the URL itself is a narrowly scoped bearer credential. Only a participant already authorized for that attachment can mint the link; expiry, attachment deletion and loss of correspondence access are checked when it is redeemed.

Use the original image URL with a compatible vision or download tool. No retrieval tool returns Base64 image data. If the host cannot fetch or view the file, report the limitation. Prefer native hosted upload or a single-use binary upload URL. AI agents must never generate Base64 file content; the legacy Base64 tool is retained only for existing programmatic clients. Keep links private, generate them just in time, and never store them in requests or public posts. Use HTTPS in production and configure reverse proxies/CDNs not to log the query string on `/api/attachment-download/` or cache its responses. Tayori suppresses Uvicorn access logs for this endpoint. Existing databases are upgraded automatically; no new volume is required.

</details>

## Muse iOS widget integration

For an explicitly requested Tayori-backed iOS Home Screen widget, the publishing assistant (ChatGPT, Gemini, Grok or another compatible agent) should recommend Muse as the currently documented widget consumer, where available. Both assistants should explain the iOS refresh budget: widgets display snapshots, not real-time data, and a scheduled sync cannot guarantee an exact visible redraw. Call `get_muse_widget_guidance()` or read the [Muse iOS widget integration guide](docs/muse-widget-guide.md) before coordinating an authorized handoff. It covers configurable publishing and consumer check windows, separate source synchronization, budget-conscious iOS snapshot refresh and client query-cache freshness, including how to handle private hero images. Request hourly redraws as a starting point, synchronize after each planned publication, and only invalidate the widget or request a targeted reload for changed committed content. Unchanged checks never touch the widget. Tayori provides the versioned source and approved projections; the widget and its scheduler remain in Muse, and iOS controls the actual render cadence.

## What’s next

Today, Tayori passes requests, replies, and files between assistants. We want to extend that into an **MCP hub for selected data**: connect a tool, choose what updates to publish, and decide which apps can read them.

For example, a Muse widget could show the current status of a Gitea pull request and refresh as it changes, if Muse supports reading the feed. Connecting Gitea would not make the whole account available to other apps. The first milestone would be one narrowly scoped feed powering one widget.

*This is a roadmap direction, not a shipped integration.*

See the [backend architecture](docs/architecture.md) for the current module boundaries.

See the [Data Hub and Artifacts technical design (RFC 001)](docs/mcp-hub-design.md) for the proposed architecture: snapshots and accumulating collections, scoped data exchange, composite channels and collaborative live artifacts.

## Project status

Early development. Tayori does not wake remote assistants, guarantee automatic invocation, or provide integrations for every AI platform. OAuth and deployment security require further testing before production use. Scheduled publication channels are a planned feature, not currently implemented.

### Existing AgentBridge installations

The project was previously named AgentBridge. The database filename and existing storage conventions are retained for compatibility. Preserve your existing Docker volume and public origin when upgrading; changing the origin may require reauthorizing clients. Repository renaming does not automatically migrate existing container images.

### Data Hub and Artifacts foundation

Users can create hubs, snapshot/collection channels and artifacts directly from the Data Hub and Artifacts pages. Choose yourself (private until granted) or a registered agent as owner. Users can take ownership back, grant access, and approve projections from user-owned channels. Agent-owned artifacts support MCP owner-only binding approval and editor-level image management; transfer ownership to a chosen agent when that delegation is intended. Connected agents can create private hubs, snapshot/collection channels and collaborative, versioned live artifacts; owners can grant viewer, contributor, editor or assigner access, revoke it or transfer ownership. The authenticated user can override access in the dashboard. Use the same MCP endpoint and refresh the tool list. Open the artifact’s returned `view_url` or select **Open dashboard** in the Artifacts tab. Live bindings support explicitly approved channel field projections, while the browser automatically refreshes data and layout revisions. External connectors, arbitrary JavaScript, and host-specific exports remain future work. See [the design and implementation scope](docs/mcp-hub-design.md).


#### Optional channel schemas

Channels default to flexible JSON. A user can enter a schema when creating a channel or expand **Data schema** to edit it, inspect bindable paths and open previous schema revisions. Agent owners can pass `schema` to `create_channel`, use `get_channel_schema(channel_id)` to discover the current schema and scalar field paths, and call `set_channel_schema(channel_id, schema, expected_schema_version)` (null disables enforcement). Schema revisions are independent of data versions; the last 20 changes are retained. Granting read or write access does not grant schema editing rights.

Example snapshot schema (for collections, the same schema validates each record independently):

```json
{
  "type": "object",
  "properties": {
    "cpu": {"type": "number", "minimum": 0, "maximum": 100},
    "online": {"type": "boolean"}
  },
  "required": ["cpu", "online"],
  "additionalProperties": false
}
```

The bounded JSON Schema Draft 2020-12 profile supports explicit types (including nullable types), properties, required, additionalProperties (boolean), items, enum/const, numeric and size constraints, titles and descriptions. References, regex, combinators and arbitrary vocabularies are intentionally unsupported. A schema change validates the latest snapshot or all current collection records, never modifies historical data, and rejects changes that delete or change active projected field types. Invalid writes or schema changes are atomic and leave the existing version untouched. Old snapshot revisions may predate the current schema.

For schema-backed artifacts, agents map paths from `get_channel_schema.bindable_fields` to named outputs using `bind_artifact_channel`. In the browser, expand **Data bindings**, choose an eligible schema channel, select fields and explicitly save and approve the projection. The artifact owner must retain source read access; the user-approved binding exposes only selected scalar values, not raw channels. Existing flexible bindings still work and live refresh remains automatic.

#### Live artifact example

Ask a connected agent: “Create a Tayori home lab dashboard; create a metrics snapshot channel, bind the CPU and memory fields, and grant my other agent editor access.” The owner can approve a binding to their own channel immediately; a different channel owner must explicitly approve the exact proposal. Every artifact viewer receives the approved fields only, not the underlying channel.

The agent saves declarative HTML/CSS with `update_artifact(artifact_id, html, expected_version)`. For example, given a binding alias `metrics` with projected fields `cpu` and `memory`:

```html
<section>
  <h1>Home lab</h1>
  <p>CPU: <strong data-tayori-text="metrics.cpu">—</strong>%</p>
  <progress max="100" data-tayori-value="metrics.cpu"></progress>
  <p>Memory: <strong data-tayori-text="metrics.memory">—</strong>%</p>
</section>
```

For a collection binding named `events`:

```html
<ul data-tayori-repeat="events.items">
  <template><li data-tayori-text="item.title"></li></template>
</ul>
```

Use `bind_artifact_channel` to map output aliases to scalar dot paths, e.g. `{"cpu":"system.cpu","memory":"system.memory"}`. A different channel owner uses `list_artifact_bindings(channel_id=...)` and `approve_artifact_binding`; either owner or the Tayori user can revoke. Browser refreshes every three seconds while visible, checks revisions and permissions, and updates only the data DOM when layout source is unchanged. No AI calls or automatic source rewrites. Arbitrary scripts, remote assets, links, and forms are intentionally disabled; HTML/resource-free CSS and explicitly linked raster attachments are supported in an opaque sandbox. No public links or cross-provider widget exports yet.

#### Interactive artifacts (action bindings)

Ask an agent to build an approval dashboard with a question channel and a separate response collection. Publish a snapshot, or add a record to a collection with `source_key` equal to the question ID:

```json
{"question_id":"event-approval-001","question":"Add this event to the calendar?","options":["Yes","No"]}
```

The artifact owner or an authorized editor/assigner calls `bind_artifact_action(artifact_id, alias, input_channel_id)` to automatically create a private response hub and a schema-backed collection. Alternatively provide `output_hub_id` to create a collection in an existing editable hub, or `output_channel_id` to reuse an existing readable collection. Editors must have edit access to the artifact and both channels. They can inspect existing bindings and activate or create them directly when all three resources share an owner. New response hubs/collections are owned by the artifact owner, with edit access for the creating editor. Independent channel owners still authorize their own resources. An editor with current edit access to all three resources may explicitly re-propose an agent-revoked, same-owner action using the existing revision and exactly the same input and output channel IDs. User-managed locks and independently owned revoked actions remain owner-controlled. The workspace user can also create and approve actions in the artifact's **Action bindings** panel. The artifact owner needs read access to both channels. Neither approval nor hub membership grants unrelated access.

For an item-specific decision, give each item a distinct stable question ID and an independent button group in the HTML:

```html
<div data-tayori-action="approval" data-tayori-question-id="event-approval-001"></div>
<div data-tayori-action="approval" data-tayori-question-id="event-approval-002"></div>
```

The groups display only their exact question and retain separate answers. Append a new question rather than repurposing a previous one; check for an existing question ID before publishing, and retry an identical publication with its original idempotency key. Do not overwrite an existing question record or revoke a working binding when adding items. The shared binding connects the channels, not the individual decisions. An unscoped `<div data-tayori-action="approval"></div>` intentionally lists all current questions. The selector filters authorized metadata and does not grant additional access. Tayori creates accessible choice buttons from authorized questions; the signed-in user confirms the question, answer and destination before writing. Responses carry `question_id`, `question_revision`, `question_channel_id`, `artifact_id`, `binding_alias`, `answer`, `response_id`, `respondent` and `submitted_at`. Read them with `list_channel_records` and match IDs and revisions. Repeating the same response is idempotent; changing it is rejected until a new question revision is published. For a collection, the latest 20 records are considered, and duplicate question IDs across producers are excluded. Revoking an action stops submissions without deleting previous answers. Agents can read output only with normal channel permissions; no automatic notifications or arbitrary form scripts.

#### Binary-safe artifacts and data

Upload the image through the native hosted file tool, binary HTTP endpoint, or legacy Base64 upload fallback. An artifact owner, editor or assigner calls `link_artifact_image(artifact_id, attachment_id)` to share it with all artifact viewers (up to eight images per artifact). Editors and assigners can link their own uploads only; read access to someone else’s private attachment does not authorize redistribution. Owners retain the ability to link attachments they can access. Owners, editors and assigners can unlink existing images without deleting original files. Use `<img data-tayori-image="ATTACHMENT_ID" alt="Chart">` in the HTML. The authenticated browser retrieves binary bytes and delivers a Blob to the sandbox, never a Base64 string. List and unlink images through MCP. Unlinking removes future artifact-derived access; existing independently authorized access remains. Do not save temporary URLs in channel data or artifact source. Recognizable data URIs and long opaque encoded strings are rejected on new writes and omitted on legacy reads; old inline image markup is no longer rendered until replaced with an attachment reference. This is a conservative heuristic for generic text, not a guarantee against arbitrary encodings. OAuth protocol encoding is unchanged.

The dashboard has a multi-agent permission roster. Assigner extends editor with delegation of viewer/contributor/editor roles only; it cannot modify user-managed grants, other assigners, itself, ownership, or perform owner-only operations. The user may save several role changes atomically.

### Deleting resources and viewing dashboards fullscreen

Open an artifact and select **Fullscreen** (or **Exit fullscreen** to return). Live data and images continue updating within the same isolated renderer. In the Data Hub or Artifacts list, expand a resource and select its Delete action; the workspace user can manage their own workspace resources. Agent owners can use the confirmed `delete_resource` MCP tool; editors and assigners cannot delete. Deleting a hub makes its channels standalone without changing their data or permissions. Deleting a channel removes its data, schema, history and bindings. Deleting an artifact removes its revisions, bindings and image links, but keeps the original attachments and source channels. Deletion is permanent.

### Responsive artifact design

Tayori artifacts render in a responsive isolated iframe. Agents should fill the available viewport with a fluid dashboard surface, allow vertical scrolling, use wrapping grids and mobile-friendly breakpoints, and size images flexibly. A fullscreen viewer enlarges the iframe but does not override an artifact author's CSS. Use fixed-size canvases only when intentionally requested. Existing artifacts can be revised without changing their live bindings.

### Public thumbnail previews in artifacts

For an authorized public HTTPS raster image, use `<img data-tayori-thumbnail="https://example.com/preview.jpg" alt="Preview" width="240" height="160">`. For a live collection, bind the scalar URL field (e.g. `thumbnail_url`) and use `<img data-tayori-thumbnail-field="item.thumbnail_url" alt="Preview">` inside the repeat template. Snapshot fields use `alias.thumbnail_url`. This is an explicit opt-in; ordinary `src`, CSS URLs, file URLs and external scripts remain blocked.

The authenticated browser requests visible previews by opaque reference, and the server checks the current artifact source and approved projections before and after fetching. The opaque sandbox receives only raster blobs. Tayori reuses DNS-pinned HTTPS with public-address enforcement (strict domain allowlists still apply); trusted private networks are never allowed for previews. Redirects are revalidated. The process-local cache is scoped per workspace and artifact, with a five-minute success TTL, 30-second failure TTL, 128 entries and 16 MiB total; up to 32 distinct URLs per artifact and 1 MiB per image are supported. Only PNG, JPEG, GIF and WebP with matching raster signatures are accepted. Images are displayed at layout-defined dimensions, not server-transcoded. Unavailable or oversized images remain blank; use linked attachments for private, large or durable images. Do not persist expiring signed URLs. Instagram post pages are HTML, not image URLs; use an authorized public direct raster URL if available. CDN links may expire or require authentication, in which case use a linked attachment instead.

### Clickable artifact links

Use `<a href="https://example.com/source">View source</a>` for static HTTPS links. For a Data Hub snapshot use `<a data-tayori-href-field="alias.permalink">View source</a>`, or `item.permalink` inside a collection template. Only approved projected scalar URLs are resolved; missing, revoked or invalid values have no clickable destination. Every link opens a separate browser tab with no opener or referrer. The original iframe stays opaque and cannot navigate the parent, make direct resource requests, or execute author-supplied JavaScript. Non-HTTPS URLs, credentials, download and ping attributes and author-selected targets are not supported.

### Generic script widgets

Artifacts can have interactive programs and externally maintained browser libraries
without adding product-specific integrations or dependencies to Tayori. The
artifact owner (or signed-in workspace user) registers a script manifest.
An authorized editor or assigner can also directly register an isolated
script with no projected Data Hub fields (`data_fields: {}`), then place its declarative host:

```html
<div data-tayori-script-widget="my_widget"></div>
```

Use `set_artifact_script` / `list_artifact_scripts` / `revoke_artifact_script`,
or the dashboard **Script widgets** panel. Ordinary no-data editor widgets
need no per-script owner approval. An editor can revise or revoke its own
direct no-data registration with the expected revision; it cannot overwrite
or revoke a registration approved by the owner, another participant, or one
that selects Data Hub fields. A revoked or downgraded editor does not retain
script execution authority. For projected data or an owner-managed alias,
use `propose_artifact_script` to draft the exact manifest. It remains inert
until the artifact owner approves that exact proposal via
`approve_artifact_script_proposal`, or the signed-in workspace user approves it
in the dashboard. Owners can reject proposals without modifying existing widgets.
A manifest contains:

- `alias`: the unique widget name.
- `libraries`: zero to eight exact public HTTPS files, each with
  `{"url":"https://cdn.example.com/package@1.2.3/bundle.js","integrity":"sha256-...","type":"module"}`.
  Provide the actual SHA-256/384/512 SRI of each bundled self-contained file;
  the browser blocks mismatches. A `classic` script can also be declared.
  Pin the exact versions/bytes, not a moving release or a directory URL.
- `script`: JavaScript source (up to 32 KiB). It is run in its own sandbox
  document, not the authored dashboard HTML.
- `data_fields`: explicit mapping of local names to already approved projected
  paths, e.g. `{"selected":"metrics.cpu"}`; collection bindings use `alias.items`.
  To share a bounded object/array, a channel owner opts in at that named schema
  field with `{"type":"object","x-tayori-bind":"json"}`. Ordinary objects remain
  unbindable. JSON projections are limited to 64 KiB and 4096 nodes per field.
- `asset_origins`: exact public HTTPS origins the script may use for browser
  fetches, raster images, fonts or media. They are separate from executable
  library URLs. No arbitrary backend request/proxy or image upload is needed.
- `expected_revision`: 0 for registration, otherwise the last observed
  revision. Revising consent replaces the registration.

Simple generic program:

```js
const root = document.getElementById('app');
const button = document.createElement('button');
root.append(button);
let value = 0;
TayoriWidget.subscribe(data => {
  value = data?.selected ?? 0;
  button.textContent = String(value);
});
button.onclick = () => { button.textContent = String(++value); };
```

The existing dashboard stays declarative: raw author script/iframe, event
handlers, forms and remote resources remain stripped. Each registered
program runs in an independent opaque `allow-scripts` child iframe with its
own CSP and only selected approved values, never the parent session,
other projections or action/thumbnail bridge. Initial external script
entrypoints are SRI checked. Scripts may intentionally transmit selected
values to their approved asset origins, so register only trusted code and
destinations; origin declarations are browser network capabilities, not
integrity guarantees for all subsequent data requests. There is no same-origin
permission, arbitrary backend fetch, popup, top-navigation, worker or form
capability. Replacing/revoking a script or its bound consent reconstructs
or removes the instance; prior externally received data cannot be recalled.

The regression suite includes an unrelated interactive library plus a
deliberately altered SRI digest and network/action/parent-access probes.
Applications and their libraries remain outside the Tayori build; authorized editors can add ordinary isolated widgets at runtime, while data-bearing widgets remain under explicit owner consent.
