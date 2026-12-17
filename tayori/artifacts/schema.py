"""Explicit, revocable projection grants for shared artifact dashboards."""

def initialize(c):
    c.execute("""CREATE TABLE IF NOT EXISTS artifact_bindings (
        artifact_id TEXT NOT NULL, alias TEXT NOT NULL, channel_id TEXT NOT NULL,
        fields TEXT NOT NULL, record_limit INTEGER NOT NULL,
        revision INTEGER NOT NULL, status TEXT NOT NULL CHECK(status IN ('pending','approved','revoked')),
        artifact_owner TEXT, channel_owner TEXT, admin_managed INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(artifact_id,alias)
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS artifact_bindings_channel ON artifact_bindings(channel_id)")
    c.execute("""CREATE TABLE IF NOT EXISTS artifact_images (
        artifact_id TEXT NOT NULL, attachment_id TEXT NOT NULL,
        PRIMARY KEY(artifact_id,attachment_id)
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS artifact_images_attachment ON artifact_images(attachment_id)")
