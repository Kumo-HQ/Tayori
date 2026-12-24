"""Shared ACLs and initial data/artifact persistence (additive migration)."""

def initialize(c):
    sql = """
        CREATE TABLE IF NOT EXISTS shared_resources (
            id TEXT PRIMARY KEY, workspace TEXT NOT NULL,
            kind TEXT NOT NULL CHECK(kind IN ('hub','channel','artifact')),
            owner TEXT, title TEXT NOT NULL, mode TEXT, hub_id TEXT,
            version INTEGER NOT NULL DEFAULT 0,
            created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS shared_resources_workspace ON shared_resources(workspace,kind,id);
        CREATE TABLE IF NOT EXISTS shared_grants (
            resource_id TEXT NOT NULL, participant TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('viewer','contributor','editor','assigner','blocked')),
            admin_managed INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(resource_id,participant)
        );
        CREATE TABLE IF NOT EXISTS shared_activity (
            seq INTEGER PRIMARY KEY AUTOINCREMENT, resource_id TEXT NOT NULL,
            actor TEXT NOT NULL, actor_kind TEXT NOT NULL, action TEXT NOT NULL,
            detail TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS shared_activity_resource ON shared_activity(resource_id,seq);
        CREATE TABLE IF NOT EXISTS shared_versions (
            resource_id TEXT NOT NULL, version INTEGER NOT NULL,
            author TEXT NOT NULL, value TEXT NOT NULL,
            created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(resource_id,version)
        );
        CREATE TABLE IF NOT EXISTS shared_records (
            resource_id TEXT NOT NULL, producer_id TEXT NOT NULL, producer TEXT NOT NULL, source_key TEXT NOT NULL,
            value TEXT NOT NULL, version INTEGER NOT NULL,
            PRIMARY KEY(resource_id,producer_id,source_key)
        );
        CREATE INDEX IF NOT EXISTS shared_records_cursor ON shared_records(resource_id,version,producer,source_key);
        CREATE TABLE IF NOT EXISTS shared_producer_ids (
            workspace TEXT NOT NULL, participant TEXT NOT NULL, id TEXT NOT NULL UNIQUE,
            PRIMARY KEY(workspace,participant)
        );
        CREATE TABLE IF NOT EXISTS channel_schema_versions (
            resource_id TEXT NOT NULL, version INTEGER NOT NULL,
            schema_json TEXT, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(resource_id,version)
        );
        CREATE TABLE IF NOT EXISTS artifact_scripts (
            artifact_id TEXT NOT NULL, alias TEXT NOT NULL,
            revision INTEGER NOT NULL, artifact_owner TEXT NOT NULL,
            manifest TEXT NOT NULL, binding_revisions TEXT NOT NULL,
            revoked INTEGER NOT NULL DEFAULT 0, admin_managed INTEGER NOT NULL DEFAULT 0,
            editor_actor TEXT,
            PRIMARY KEY(artifact_id,alias)
        );
        CREATE TABLE IF NOT EXISTS artifact_script_proposals (
            proposal_id TEXT PRIMARY KEY, artifact_id TEXT NOT NULL, alias TEXT NOT NULL,
            artifact_owner TEXT NOT NULL, proposer TEXT NOT NULL, expected_revision INTEGER NOT NULL,
            manifest TEXT NOT NULL, binding_revisions TEXT NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected','invalidated')),
            created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, decided TEXT
        );
        CREATE INDEX IF NOT EXISTS artifact_script_proposals_artifact ON artifact_script_proposals(artifact_id,status,created,proposal_id);
        CREATE TABLE IF NOT EXISTS shared_operations (
            resource_id TEXT NOT NULL, actor TEXT NOT NULL, operation_key TEXT NOT NULL,
            fingerprint TEXT NOT NULL, version INTEGER NOT NULL,
            PRIMARY KEY(resource_id,actor,operation_key)
        );
    """
    for statement in sql.split(";"):
        if statement.strip():
            c.execute(statement)

    # Existing registrations were owner/admin-approved; never give editors
    # control of migrated aliases.
    if "editor_actor" not in {row[1] for row in c.execute("PRAGMA table_info(artifact_scripts)")}:
        c.execute("ALTER TABLE artifact_scripts ADD COLUMN editor_actor TEXT")

    # SQLite cannot alter a CHECK constraint in place. Preserve every existing grant.
    definition=c.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='shared_grants'").fetchone()[0]
    if "'assigner'" not in definition:
        c.execute("ALTER TABLE shared_grants RENAME TO shared_grants_legacy")
        c.execute("""CREATE TABLE shared_grants (
            resource_id TEXT NOT NULL, participant TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('viewer','contributor','editor','assigner','blocked')),
            admin_managed INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(resource_id,participant)
        )""")
        c.execute("INSERT INTO shared_grants SELECT resource_id,participant,role,admin_managed FROM shared_grants_legacy")
        c.execute("DROP TABLE shared_grants_legacy")

    from ..artifacts.schema import initialize as initialize_artifacts
    initialize_artifacts(c)
