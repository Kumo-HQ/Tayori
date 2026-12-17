"""Additive database initialization; preserve all legacy table and column names."""
from contextlib import closing
from .database import db
from ..resources.schema import initialize as initialize_resources


def initialize_database(init_browser):
    with closing(db()) as c, c:
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("BEGIN IMMEDIATE")  # Preserve grants atomically across schema upgrades.
        c.execute("""CREATE TABLE IF NOT EXISTS requests(
        id text PRIMARY KEY, creator text NOT NULL, assignee text NOT NULL,
        title text NOT NULL, instructions text NOT NULL, refs text NOT NULL,
        status text NOT NULL DEFAULT 'pending', created text NOT NULL DEFAULT CURRENT_TIMESTAMP,
        lease_until text, response text, response_refs text,
        completed text, acknowledged text, accepted_at text)""")
        if "workspace" not in {row["name"] for row in c.execute("PRAGMA table_info(requests)")}:
            c.execute("ALTER TABLE requests ADD COLUMN workspace text NOT NULL DEFAULT 'legacy'")
        if "accepted_at" not in {row["name"] for row in c.execute("PRAGMA table_info(requests)")}:
            c.execute("ALTER TABLE requests ADD COLUMN accepted_at text")
        if "dispatch_id" not in {row["name"] for row in c.execute("PRAGMA table_info(requests)")}:
            c.execute("ALTER TABLE requests ADD COLUMN dispatch_id text")
        if "expects_response" not in {row["name"] for row in c.execute("PRAGMA table_info(requests)")}:
            c.execute("ALTER TABLE requests ADD COLUMN expects_response INTEGER NOT NULL DEFAULT 1 CHECK(expects_response IN (0,1))")
        c.execute("CREATE INDEX IF NOT EXISTS requests_dispatch ON requests(workspace,creator,dispatch_id)")
        c.execute("CREATE INDEX IF NOT EXISTS requests_workspace ON requests(workspace,creator,assignee)")
        c.execute("CREATE TABLE IF NOT EXISTS participants (owner text NOT NULL, name text NOT NULL, token_hash text UNIQUE, PRIMARY KEY(owner,name))")
        columns={r[1] for r in c.execute("PRAGMA table_info(participants)")}
        if "provider" not in columns: c.execute("ALTER TABLE participants ADD COLUMN provider text NOT NULL DEFAULT 'other'")
        if "display_name" not in columns: c.execute("ALTER TABLE participants ADD COLUMN display_name text")
        c.execute("CREATE TABLE IF NOT EXISTS attachments(id TEXT PRIMARY KEY,workspace TEXT NOT NULL,uploader TEXT NOT NULL,filename TEXT NOT NULL,mime_type TEXT NOT NULL,size INTEGER NOT NULL,sha256 TEXT NOT NULL,data BLOB NOT NULL,created TEXT DEFAULT CURRENT_TIMESTAMP)")
        c.execute("CREATE TABLE IF NOT EXISTS request_attachments(request_id TEXT NOT NULL,attachment_id TEXT NOT NULL,direction TEXT NOT NULL,PRIMARY KEY(request_id,attachment_id,direction))")
        c.execute("CREATE INDEX IF NOT EXISTS attachment_links ON request_attachments(attachment_id)")
        c.execute("CREATE TABLE IF NOT EXISTS attachment_uploads(token TEXT PRIMARY KEY,workspace TEXT NOT NULL,uploader TEXT NOT NULL,expires INTEGER NOT NULL)")
        c.execute("CREATE TABLE IF NOT EXISTS attachment_downloads(token_hash TEXT PRIMARY KEY,attachment_id TEXT NOT NULL,workspace TEXT NOT NULL,participant TEXT NOT NULL,expires INTEGER NOT NULL)")
        c.execute("CREATE INDEX IF NOT EXISTS attachment_download_expiry ON attachment_downloads(expires)")
        c.execute("""CREATE TABLE IF NOT EXISTS binary_upload_grants(
            token_hash TEXT PRIMARY KEY, workspace TEXT NOT NULL, participant TEXT NOT NULL,
            filename TEXT NOT NULL, mime_type TEXT NOT NULL, size INTEGER NOT NULL, expires INTEGER NOT NULL)""")
        c.execute("CREATE INDEX IF NOT EXISTS binary_upload_grants_expiry ON binary_upload_grants(expires)")
        c.execute("CREATE INDEX IF NOT EXISTS binary_upload_grants_owner ON binary_upload_grants(workspace,participant)")
        initialize_resources(c)
        init_browser(c)
