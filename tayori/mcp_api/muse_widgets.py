"""Opt-in integration guidance for Muse clients, not a widget runtime."""

def get_muse_widget_guidance() -> dict:
    """Read-only setup/troubleshooting guide for Muse iOS Home Screen widgets backed by an authorized Tayori artifact. Covers versioned sync, snapshot rendering, stale query caches, private images, and verification. Use only for an explicitly requested Muse widget integration."""
    return {
        "guide_version": 1,
        "scope": (
            "For Muse iOS Home Screen widgets consuming Tayori artifacts. This is "
            "client-side guidance, not a Tayori widget, scheduled job or automatic wake-up. "
            "Check host capabilities and obtain user authorization before creating a widget "
            "or scheduling a check; ordinary Tayori dashboard workflows are unchanged."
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
        "data_sync": {
            "suggested_check_interval_minutes": 30,
            "on_rerender_when_stale": True,
            "rules": [
                "Schedule a bounded check in Muse, if supported. On widget render or "
                "full-space open, trigger the same check if the last check is stale; "
                "do not fetch from Tayori on every client query or every timer tick.",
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
                "last-successful-content timestamps distinct."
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
            "suggested_ios_refresh_interval_minutes": 15,
            "rules": [
                "An iOS widget displays a system-rendered snapshot, not the authenticated "
                "Tayori dashboard as a live web page. Render the Muse-hosted, authorized "
                "snapshot instead; a widget tap can open the full Muse space and links.",
                "Request the refresh interval if the widget host supports it. iOS "
                "controls actual execution and can defer refresh; never promise a "
                "15-minute deadline. Sync checks and widget re-renders are separate.",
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
                "The 60-second poll reads the widget's local/server snapshot, not "
                "Tayori itself, and runs only while the host permits execution.",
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
            "requested timeline refresh and actual rendering. Do not stack long "
            "independent intervals and assume an exact total delay.",
            "If opening the widget immediately shows the latest note while the Home "
            "Screen does not, verify query invalidation/refetch on mount, focus, "
            "reconnect and visibility return; changing only the scheduler is insufficient.",
            "Publish or select an authorized test revision with a changed title and "
            "hero image; verify exactly one sync, the stored matching version/bytes, "
            "the new result on the next actual Home Screen render WITHOUT opening "
            "the widget, and correct full-space links. Test unchanged data, overlapping "
            "checks, temporary failure and revocation. Label actual iOS verification "
            "pending if only server/UI data was inspected."
        ]
    }
