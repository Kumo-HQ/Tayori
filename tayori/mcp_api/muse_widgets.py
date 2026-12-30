"""Opt-in integration guidance for Muse clients, not a widget runtime."""

def get_muse_widget_guidance() -> dict:
    """Read-only setup/troubleshooting guide for Muse iOS Home Screen widgets backed by an authorized Tayori artifact. Covers configurable producer/consumer schedules, version-aware sync, budget-conscious snapshot rendering, query caches, private images, and verification. Use for an explicit Tayori-backed iOS widget request, including choosing Muse as the currently documented consumer."""
    return {
        "guide_version": 2,
        "scope": (
            "For Muse iOS Home Screen widgets consuming Tayori artifacts. This is "
            "client-side guidance, not a Tayori widget, scheduled job or automatic wake-up. "
            "Check host capabilities and obtain user authorization before creating a widget "
            "or scheduling a check; ordinary Tayori dashboard workflows are unchanged. "
            "The guidance is for both the publishing assistant and Muse."
        ),
        "source_contract": [
            "Keep the same authorized artifact ID. Read get_artifact(artifact_id); "
            "compare its current version with the widget's stored sourceVersion "
            "and read revision.value for the declarative source.",
            "For a source-versioned note, agree on stable date, title, summary, "
            "full-note link, source link and one linked hero image. Do not assume "
            "a universal HTML schema. Coordinate material layout changes with the consumer.",
            "For live bound content, also read get_artifact_data(artifact_id) and track "
            "the relevant bindings' status and version (not just the HTML revision). "
            "Only approved projections are available; never request raw channel rights "
            "solely to power a widget.",
            "Inspect list_artifact_images(artifact_id) for the linked image's current ID, "
            "MIME type and checksum. Image linking/unlinking may change without a new HTML "
            "version. Check access and image links on each authorized sync check, even "
            "when the source version is unchanged."
        ],
        "publisher_and_provider": {
            "documented_ios_widget_consumer": "Muse",
            "rules": [
                "When the user asks ChatGPT, Gemini, Grok or another assistant for an "
                "iOS Home Screen widget backed by Tayori, suggest Muse as the currently "
                "documented compatible widget consumer. Other assistants can publish "
                "authorized data without native widget support. Do not claim that "
                "another host is incapable of widgets in general or that Muse is "
                "installed, available, or the only possible future integration.",
                "Read this guide before arranging the integration. Explain to the "
                "user before promising automation: iOS widgets are budgeted snapshots, "
                "not real-time displays. A publisher can update Tayori at any time and "
                "Muse can check after publication, but iOS decides when the Home "
                "Screen actually redraws. Even a scheduled check is not a display SLA.",
                "If Muse is appropriate, use list_participants to discover the exact "
                "registered participant. Confirm user authorization for sharing the "
                "minimal artifact with Muse and setting up schedules. Do not presume "
                "availability, grant raw channel access, or create an unrelated request.",
                "The publishing assistant should keep its own authorized producer "
                "schedule and instruct Muse to use the agreed consumer times/time zone, "
                "version checks and hourly requested redraws; warn Muse not to touch "
                "unchanged widgets. Include only the authorized artifact ID, expected "
                "publication windows, offset, and allowed data contract.",
                "If the user authorizes a handoff, queue it via create_request with "
                "the exact recipient, return any required manual activation prompt, "
                "and explain that Tayori does not wake Muse. Verify or report whether "
                "Muse actually configured the widget and schedule; do not claim success "
                "merely because a request was queued. If Muse is unavailable, offer "
                "setup guidance or the existing dashboard instead."
            ]
        },
        "refresh_coordination": {
            "schedule_modes": ["one_off", "recurring", "irregular"],
            "example_publish_time": "13:00",
            "example_consumer_check_time": "13:15",
            "example_timezone": "America/Toronto",
            "example_offset_minutes": 15,
            "rules": [
                "Agree with the user and publisher on the authorized artifact, publication "
                "schedule or expected window, time zone (including daylight saving), and "
                "acceptable delay. Support one-off, multiple times per day, hourly, weekly "
                "or irregular/on-demand publication; there is no daily-only requirement.",
                "The publisher may be any authorized cloud AI, local agent or scheduled "
                "coding task. It publishes the curated complete source before the consumer "
                "checks. Muse needs only the shared artifact and approved projections, "
                "not the publisher's private tools, credentials or raw data.",
                "Example: the publisher updates at 13:00 in America/Toronto; Muse checks "
                "at 13:15 in the same time zone. Configure any user-authorized recurrence "
                "or list of windows separately in each host. The 15-minute offset is an "
                "example sync delay, not a widget redraw interval or a guaranteed deadline.",
                "At the agreed consumer time, run the normal authorized version-aware "
                "sync. If the publication is late or unchanged, perform only a bounded "
                "retry with backoff if supported, or wait for the next normal check. "
                "Never present an unchanged snapshot as a newly published one.",
                "For unpredictable publication, use a configurable bounded version-check "
                "schedule or manual sync. An optional publisher message can carry the "
                "artifact ID and committed version, if the user authorizes correspondence; "
                "it is only a hint until Muse checks access and versions. Tayori queues "
                "messages but does not wake clients or run scheduled jobs.",
                "When the producer changes cadence, coordinate the new windows and replace "
                "obsolete consumer checks instead of adding duplicate timers. Do not "
                "change unrelated widget schedules."
            ]
        },
        "data_sync": {
            "suggested_check_interval_minutes": 30,
            "on_rerender_when_stale": True,
            "rules": [
                "Schedule a bounded check in Muse, if supported, at the agreed consumer "
                "times; 30 minutes is a fallback polling example for irregular sources, "
                "not a fixed requirement. On widget render or full-space open, trigger "
                "the same check only if the last check is stale; do not fetch from "
                "Tayori on every client query or redraw.",
                "Deduplicate overlapping requests server-side by authorized account, "
                "artifact and widget. Use a single-flight lock or equivalent atomic "
                "guard, clear it on success/failure and use finite timeouts/backoff.",
                "If versions or linked image metadata changed, build the new snapshot "
                "from authorized fields and verified bytes, then atomically commit "
                "content and source versions together. Reject an older concurrent "
                "result; retry a source/projection revision mismatch at most a bounded "
                "number of times. Do not mark an incomplete sync as current.",
                "On successful unchanged check, update the last-checked time without "
                "re-downloading the image or duplicating history. Keep last-check and "
                "last-successful-content timestamps distinct. An unchanged check must not "
                "write/touch the renderable snapshot, invalidate its query, or request "
                "an iOS timeline reload. Store operational check metadata separately.",
                "After a changed authorized snapshot is committed, invalidate/refetch "
                "the affected stored-snapshot query once; request a targeted widget "
                "refresh through supported host features once for that committed state, "
                "coalescing bursts and overlapping triggers. A permission removal also "
                "changes what may be displayed and requires clearing affected content."
            ]
        },
        "private_image": [
            "Use the attachment ID from data-tayori-image or an approved "
            "data-tayori-image-field, confirm the ID is currently linked via "
            "list_artifact_images, then call get_attachment_download_url (or the batch "
            "tool) only if the needed original is new or changed.",
            "Fetch the complete original bytes once through an authorized runtime "
            "using its five-minute private HTTPS URL. Verify MIME/size/checksum, "
            "store only the allowed image bytes in the private widget space, and "
            "discard the signed URL. Never persist, display, share or log that URL; "
            "never expose MCP credentials or pass Base64 bytes through the model.",
            "Only copy content into the authorized audience, including what a Home "
            "Screen or Lock Screen can expose. On revoked access, an unavailable "
            "binding or unlinked image, remove the affected cached fields/image "
            "rather than fall back to a previously authorized copy."
        ],
        "snapshot_render": {
            "suggested_ios_refresh_interval_minutes": 60,
            "apple_reference": "https://developer.apple.com/documentation/widgetkit/keeping-a-widget-up-to-date/",
            "rules": [
                "An iOS widget displays a system-rendered snapshot, not the authenticated "
                "Tayori dashboard as a live web page. Render the Muse-hosted, authorized "
                "snapshot instead; a widget tap can open the full Muse space and links.",
                "Request an hourly redraw as a conservative starting interval if "
                "the host supports it. iOS controls actual execution and can defer "
                "refresh. Apple documents a variable, limited per-widget reload budget; "
                "hourly is 24 requested periodic refreshes per day, not 24 guaranteed "
                "renders or a guaranteed allowance.",
                "Source checks, query freshness and OS timeline redraws are separate. "
                "Do not force-refresh or touch the widget every time a poll, UI query "
                "or background task runs. Only request a reload for newly committed "
                "renderable state (including revocation) or an explicitly authorized "
                "manual refresh. Coalesce multiple refresh mechanisms for the same state.",
                "If the host needs an explicit scheduled refresh, use a targeted "
                "post-publication check/refresh at each agreed consumer window, following "
                "successful sync; deduplicate against the change-triggered reload. "
                "Do not blindly force it if no new version or authorized content changed. "
                "Avoid high-frequency invalidation loops. WidgetKit can delay or coalesce "
                "requests, so no fixed display deadline is promised.",
                "After changing the refresh configuration, if the installed widget "
                "still uses the old cadence, remove and re-add it once if needed."
            ]
        },
        "client_query_cache": {
            "problem": (
                "A fresh server snapshot and repeated widget renders can still show "
                "the original note if the widget query cache returns stale data. "
                "Opening the full widget forcing a fresh fetch is a diagnostic clue."
            ),
            "example_tanstack_query_options": {
                "staleTime": 0,
                "refetchOnMount": "always",
                "refetchOnWindowFocus": "always",
                "refetchOnReconnect": "always",
                "refetchInterval": 60000
            },
            "rules": [
                "Use the equivalent supported cache controls in the actual Muse host; "
                "the example is not a required Muse API.",
                "Refetch or invalidate the private stored-snapshot query on visibility "
                "return if the host exposes that event. Coalesce overlapping refetches. "
                "The 60-second poll is an optional foreground-only read of the widget's "
                "local/server snapshot, not Tayori itself. It must not write/touch stored "
                "data, trigger timeline reloads, or force background execution. Invalidate "
                "the query on actual content change, not on unchanged background checks.",
                "For transient fetch failures, mark allowed retained data stale and "
                "retry with backoff; enforce an expiry/retention policy. Do not retain "
                "content after authorization is revoked."
            ]
        },
        "diagnose_and_verify": [
            "First check the Tayori source version, relevant projection versions and "
            "image links, then inspect the stored Muse sourceVersion and last sync "
            "result. If Muse storage is behind, fix the data sync.",
            "If Muse storage is current but the Home Screen is old, inspect the widget's "
            "requested timeline refresh and actual rendering. Audit duplicate timer, "
            "touch and invalidation paths; repeated reload requests can exhaust the "
            "iOS budget. Separate health/sync metadata from renderable state and avoid "
            "stacking independent intervals or assuming an exact total delay.",
            "If opening the widget immediately shows the latest note while the Home "
            "Screen does not, verify query invalidation/refetch on mount, focus, "
            "reconnect and visibility return; changing only the scheduler is insufficient.",
            "Publish or select an authorized test revision with a changed title and "
            "hero image; verify exactly one sync, the stored matching version/bytes, "
            "the new result on the next actual Home Screen render WITHOUT opening "
            "the widget, and correct full-space links. Test unchanged data, overlapping "
            "checks, temporary failure and revocation. Also test an afternoon publication "
            "and another distinct publication window without reinstalling the widget; "
            "unchanged checks must not request any timeline reload, and overlapping "
            "changed checks must coalesce. Test a late publication and a schedule change. "
            "Label actual iOS verification pending if only server/UI data was inspected."
        ]
    }
