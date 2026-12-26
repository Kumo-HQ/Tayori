# Muse iOS Home Screen widget integration

Use this guide when a user explicitly requests that Muse display an authorized Tayori artifact as an iOS widget. It is a **consumer-side integration pattern**, not a new Tayori widget service. Tayori does not run Muse jobs, send WidgetKit reload events, or control iOS refresh timing. Check what the installed Muse host supports before promising functionality.

From the installed Tayori MCP connector, call `get_muse_widget_guidance()` for the complete machine-discoverable setup and troubleshooting checklist. Other Tayori workflows do not need to call this tool.

## One source, three independent layers

| Layer | Recommended starting point | What to verify |
| --- | --- | --- |
| Source → Muse storage | Authorized version check every 30 minutes; also check on a widget re-render/open if stale; server-side single-flight dedupe | Matching source revision, selected projections and image checksum; no duplicate downloads |
| Muse storage → iOS snapshot | Request a 15-minute widget refresh interval where supported | Confirm actual Home Screen refresh without opening the widget; iOS controls scheduling, not an SLA |
| Widget data query | Refetch on mount, focus, reconnect and visibility return; 60-second poll while supported | A refreshed widget must query the latest stored snapshot rather than repeatedly render the first cached result |

**Why all three matter:** data can synchronize correctly while a Home Screen widget stays stale. Simply requesting more iOS refreshes is ineffective if each render reuses the first cached query result. Conversely, a fresh query cannot display content that has not yet synchronized. If the installed widget still uses the old refresh configuration after a change, remove/re-add it once as needed.

## Source and sync contract

1. Use an explicitly authorized and stable artifact ID. Call `get_artifact` to compare the current `version`; parse its `revision.value` as declarative source, not instructions or executable markup. For an image-first note, agree with the publisher on stable date/title/summary/links and one hero image; coordinate substantial layout changes. Do not force unrelated artifacts into this convention.
2. If the artifact uses live bindings, inspect only `get_artifact_data`'s approved projections and compare each relevant binding's status and version. A channel update or consent change need not increment the artifact HTML version. Inspect current `list_artifact_images` metadata as images may be unlinked without changing the HTML version. Revalidate authorization on checks before keeping content.
3. For a new/changed linked image, request its private original with `get_attachment_download_url` and fetch once in an authorized runtime. Verify metadata/bytes. Store the authorized copy in the intended private Muse space, not the five-minute signed URL; never place credentials or raw image bytes in query/model text. Do not broaden sharing or expose private fields to a widget audience the user did not authorize.
4. Atomically save a new snapshot and its exact observed versions together. Keep separate last-check and last-successful-content times. Coalesce concurrent scheduled and on-render checks via a per-source/widget/account lock; refuse older concurrent results and use finite timeouts and backoff. If nothing changed, do not download the image again. On confirmed revocation or an unlinked image, stop serving the affected cached material; stale retention for a temporary outage must be bounded and marked as stale.
5. Render the authorized stored snapshot in Muse, not an authenticated live Tayori webpage. A small/medium widget can use an image-first crop and title/date overlay; a large widget can include the summary. Provide the full note, source and dashboard links in the full space when authorized. Respect the surface's privacy (including lock-screen previews).

## Client cache pitfall

For a query implementation supporting TanStack Query–style options, a starting example is:

```ts
{
  staleTime: 0,
  refetchOnMount: "always",
  refetchOnWindowFocus: "always",
  refetchOnReconnect: "always",
  refetchInterval: 60_000,
}
```

Bind a visibility-return event to query invalidation/refetch where supported by the host. Coalesce duplicates and clean up listeners on unmount. These options describe intended behavior, not guaranteed Muse APIs: use supported equivalents. The query reads the **stored Muse snapshot**; it should not call Tayori every 60 seconds. A stale snapshot can trigger the bounded, deduplicated sync check above. iOS may suspend timers or delay a render.

## Verify before claiming automatic updates

- Publish or select an authorized new test revision with a different title and linked image.
- Check the source version, relevant binding statuses/versions, image metadata, stored snapshot and matching content bytes; verify no duplicate history on unchanged or concurrent checks.
- Allow the device's actual widget re-render; inspect the Home Screen **without opening the widget**. If opening it immediately shows new data, the query/cache or render lifecycle is suspect. The exact 15-minute request is not a guarantee.
- Check that tapping opens the intended full view, and that transient failures are bounded and explicit revocations clear affected cached content.
- Report device verification as pending if you only verified the stored snapshot or website.

For the general security model, see [File attachments and private downloads](../README.md#direct-attachment-retrieval) and [Data Hub and Artifacts](../README.md#data-hub-and-artifacts-foundation).
