"""Transaction-scoped authorization for hubs, channels and artifact source."""
from ..core.inline_binary import clean, reject
from . import contracts
import hashlib
import json
import os
import uuid
from contextlib import closing, contextmanager
from typing import Literal, Any
from ..core.database import db
from ..core.identity import identity, workspace, participants

Role = Literal["viewer", "contributor", "editor", "assigner"]
GRANT_ROLES = ("viewer", "contributor", "editor", "assigner")
Kind = Literal["hub", "channel", "artifact"]
LEVEL = {"blocked": 0, "viewer": 1, "contributor": 2, "editor": 3, "assigner": 3, "owner": 4}
MAX_VALUE = 128 * 1024
MAX_RECORDS = 10000
MAX_RESOURCES = 250
MAX_OPERATIONS = 2000
HISTORY = 50
# Reserved browser-user owner, never a valid MCP participant name.
USER_OWNER = "@user"

@contextmanager
def transaction(write=False):
    with closing(db()) as c, c:
        c.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield c

def registered(c, scope, name):
    if scope == "legacy":
        return name in participants
    return c.execute("SELECT 1 FROM participants WHERE owner=? AND name=?", (scope,name)).fetchone() is not None

def principal(c):
    scope, actor = workspace.get(), identity.get()
    if actor==USER_OWNER or not registered(c,scope,actor):
        raise ValueError("Participant unavailable")
    return scope, actor

def resource(c, scope, rid):
    row = c.execute("SELECT * FROM shared_resources WHERE workspace=? AND id=?", (scope,rid)).fetchone()
    if not row:
        raise ValueError("Resource not found or not accessible")
    return dict(row)

def effective(c, r, actor):
    if r["owner"] == actor:
        return "owner"
    row = c.execute("SELECT role FROM shared_grants WHERE resource_id=? AND participant=?", (r["id"],actor)).fetchone()
    return row["role"] if row else "blocked"

def require(c, scope, rid, actor, level=1, kind=None):
    r = resource(c,scope,rid)
    if (kind and r["kind"] != kind) or LEVEL[effective(c,r,actor)] < level:
        raise ValueError("Resource not found or not accessible")
    return r

def audit(c,r,actor,action,detail=None,admin=False):
    c.execute("INSERT INTO shared_activity(resource_id,actor,actor_kind,action,detail) VALUES (?,?,?,?,?)",
              (r["id"],actor,"user" if admin else "agent",action,json.dumps(detail or {},ensure_ascii=False)))

def encode(value):
    try:
        raw = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",",":"))
        if len(raw.encode()) > MAX_VALUE: raise ValueError("Payload exceeds 128 KiB")
    except (TypeError, OverflowError, RecursionError, UnicodeError) as exc:
        raise ValueError("Invalid JSON payload") from exc
    return raw

def _create(c,scope,actor,kind,title,mode=None,hub_id=None,admin=False,owner=None,schema=None,response_artifact_id=None):
    title = title.strip()
    if not title or len(title)>120: raise ValueError("Title must contain 1–120 characters")
    reject(title)
    if kind not in ("hub","channel","artifact"): raise ValueError("Invalid resource kind")
    if kind=="channel":
        if mode not in ("snapshot","collection"): raise ValueError("Invalid channel mode")
        if hub_id:
            if admin:
                if resource(c,scope,hub_id)["kind"]!="hub": raise ValueError("Invalid hub")
            else:
                require(c,scope,hub_id,actor,3,"hub")
    elif mode is not None or hub_id or schema is not None:
        raise ValueError("Only channels have a mode or parent hub")
    if response_artifact_id and not admin:
        # Only the action service may request narrowly delegated creation of new
        # response resources. Never modify existing resource grants or ownership.
        artifact=require(c,scope,response_artifact_id,actor,3,"artifact")
        if owner!=artifact["owner"] or not owner_exists(c,scope,owner) or not (kind=="hub" or (kind=="channel" and mode=="collection" and schema is not None)):
            raise ValueError("Invalid delegated response resource")
    elif admin:
        if owner != USER_OWNER and not registered(c,scope,owner): raise ValueError("Participant unavailable")
    else:
        owner=actor
    if c.execute("SELECT count(*) FROM shared_resources WHERE workspace=?",(scope,)).fetchone()[0]>=MAX_RESOURCES:
        raise ValueError("Workspace resource limit reached")
    rid=str(uuid.uuid4())
    c.execute("INSERT INTO shared_resources(id,workspace,kind,owner,title,mode,hub_id) VALUES (?,?,?,?,?,?,?)",
              (rid,scope,kind,owner,title,mode,hub_id))
    r=resource(c,scope,rid)
    audit(c,r,actor,"created",{"owner":owner},admin)
    if response_artifact_id and not admin and actor!=owner:
        c.execute("INSERT INTO shared_grants VALUES(?,?,?,?)",(rid,actor,"editor",0))
        audit(c,r,actor,"grant",{"target":actor,"role":"editor","response_artifact_id":response_artifact_id})
    result=public(r,effective(c,r,actor) if not admin else "owner")
    if kind=="channel":
        state,changed=contracts.change(c,r,schema,0)
        if changed: audit(c,r,actor,"schema_updated",{"schema_version":state["schema_version"],"enforced":True},admin)
        result.update(state)
    return result


def create(kind,title,mode=None,hub_id=None,schema=None):
    with transaction(True) as c:
        scope,actor=principal(c)
        return _create(c,scope,actor,kind,title,mode,hub_id,schema=schema)


def admin_create(scope,kind,title,mode=None,hub_id=None,owner=USER_OWNER,grants=None,schema=None):
    """Create in the authenticated browser user's workspace. Private by default."""
    with transaction(True) as c:
        created=_create(c,scope,scope,kind,title,mode,hub_id,admin=True,owner=owner,schema=schema)
        for target,role in (grants or {}).items():
            if role not in (*GRANT_ROLES,"blocked"): raise ValueError("Invalid role")
            if target!=owner and role!="blocked":
                change_access(c,scope,scope,created["id"],target,"grant",role,admin=True)
        return created


def owner_exists(c,scope,owner):
    return owner==USER_OWNER or bool(owner and registered(c,scope,owner))


def public(r,role):
    result={k:v for k,v in r.items() if k!="workspace"} | {"role":role}
    if r["kind"]=="artifact": result["view_url"]=os.getenv("PUBLIC_URL","http://localhost:8000").rstrip("/")+"/dashboard/artifact/"+r["id"]
    return result

def list_resources(kind: Kind | None = None, hub_id: str | None = None) -> list[dict]:
    """List only Tayori hubs, channels or artifacts you can access. Hub membership does not grant channel access."""
    with transaction() as c:
        scope,actor=principal(c)
        rows=c.execute("SELECT * FROM shared_resources WHERE workspace=? AND (? IS NULL OR kind=?) AND (? IS NULL OR hub_id=?) ORDER BY title,id",(scope,kind,kind,hub_id,hub_id))
        result=[]
        for row in rows:
            role=effective(c,row,actor)
            if LEVEL[role]==0: continue
            item=public(dict(row),role)
            if row["kind"]=="channel":
                contract=contracts.current(c,row["id"])
                item.update(schema_version=contract["schema_version"],schema_enforced=contract["schema"] is not None)
            result.append(item)
        return result

def create_hub(title: str) -> dict:
    """Create a private Tayori Data Hub. Your authenticated participant becomes its owner. When creating a hub for an artifact, publish structured data to its channels and bind the relevant authorized channels rather than hardcoding records."""
    return create("hub",title)

def create_channel(title: str, mode: Literal["snapshot","collection"]="snapshot", hub_id: str | None=None, schema: dict[str,Any] | None=None) -> dict:
    """Create a private data channel owned by you. Optionally place it in a hub you can edit. Snapshot is latest JSON state; collection accumulates producer-keyed records. Optional local JSON Schema validates a snapshot or each collection record. Omit schema for flexible JSON."""
    if mode not in ("snapshot","collection"): raise ValueError("Invalid channel mode")
    return create("channel",title,mode,hub_id,schema)

def create_artifact(title: str) -> dict:
    """Create a private shared artifact owned by you. Open its view_url in Tayori. Save responsive declarative HTML/CSS with update_artifact; use approved channel bindings for live values. Design for narrow mobile, desktop, and fullscreen viewports rather than a fixed canvas unless explicitly requested. Discover relevant channels first; automatically bind clearly related authorized data, or ask if the relationship or sharing scope is unclear."""
    return create("artifact",title)

def permissions(c,r):
    return {"resource_id":r["id"],"owner":r["owner"],"grants":[dict(x) for x in c.execute("SELECT participant,role,admin_managed FROM shared_grants WHERE resource_id=? ORDER BY participant",(r["id"],))]}

def require_access_manager(c,scope,rid,actor):
    r=resource(c,scope,rid)
    if effective(c,r,actor) not in ("owner","assigner"):
        raise ValueError("Resource not found or not accessible")
    return r


def list_permissions(resource_id: str) -> dict:
    """Inspect permissions for a Tayori resource you own or manage as assigner."""
    with transaction() as c:
        scope,actor=principal(c)
        return permissions(c,require_access_manager(c,scope,resource_id,actor))

def change_access(c,scope,actor,rid,target,action,role=None,admin=False):
    from ..artifacts.bindings import invalidate
    r=resource(c,scope,rid) if admin else require_access_manager(c,scope,rid,actor)
    delegated=not admin and effective(c,r,actor)=="assigner"
    if delegated and (action=="transfer" or target==actor or role=="assigner"):
        raise ValueError("Assigner cannot transfer ownership, modify self, or appoint another assigner")
    if action not in ("grant","revoke","transfer"): raise ValueError("Invalid permission action")
    if target==r["owner"]:
        if not (admin and action=="revoke"): raise ValueError("Target is already the owner")
        c.execute("UPDATE shared_resources SET owner=NULL WHERE id=?",(rid,))
        invalidate(c,rid)
        audit(c,r,actor,"owner_revoked",{"target":target},True)
    if target==USER_OWNER and not (admin and action=="transfer"):
        raise ValueError("User ownership can only be assigned in the dashboard")
    if action!="revoke" and target!=USER_OWNER and not registered(c,scope,target): raise ValueError("Participant unavailable")
    existing=c.execute("SELECT admin_managed,role FROM shared_grants WHERE resource_id=? AND participant=?",(rid,target)).fetchone()
    if delegated and existing and existing["role"]=="assigner":
        raise ValueError("Assigner cannot modify another assigner")
    if not admin and existing and existing["admin_managed"]:
        raise ValueError("Permission controlled by the Tayori user")
    if action=="transfer":
        c.execute("UPDATE shared_resources SET owner=? WHERE id=?",(target,rid))
        invalidate(c,rid)
        c.execute("DELETE FROM shared_grants WHERE resource_id=? AND participant=?",(rid,target))
        # Former owner receives no automatic grant: the new owner can explicitly grant one.
        audit(c,r,actor,"ownership_transferred",{"previous":r["owner"],"target":target},admin)
    else:
        if action=="grant" and role not in GRANT_ROLES: raise ValueError("Invalid role")
        role=role if action=="grant" else "blocked"
        if action=="revoke": invalidate(c,rid,target)
        elif LEVEL[role]<3:
            from ..artifacts.scripts import invalidate_editor
            invalidate_editor(c,rid,target)
        c.execute("INSERT INTO shared_grants VALUES(?,?,?,?) ON CONFLICT(resource_id,participant) DO UPDATE SET role=excluded.role,admin_managed=excluded.admin_managed",
                  (rid,target,role,int(admin)))
        audit(c,r,actor,action,{"target":target,"role":role},admin)
    return permissions(c,resource(c,scope,rid))

def grant_access(resource_id: str, participant: str, role: Role) -> dict:
    """Owner or assigner: grant or change a registered participant's access. Owners may appoint assigners; assigners may only grant viewer, contributor or editor, never alter user-managed grants, themselves, other assigners or ownership."""
    with transaction(True) as c:
        scope,actor=principal(c)
        return change_access(c,scope,actor,resource_id,participant,"grant",role)

def revoke_access(resource_id: str, participant: str) -> dict:
    """Owner or assigner: revoke access immediately. Assigners cannot revoke themselves, other assigners, the owner or user-managed grants."""
    with transaction(True) as c:
        scope,actor=principal(c)
        return change_access(c,scope,actor,resource_id,participant,"revoke")

def transfer_ownership(resource_id: str, participant: str) -> dict:
    """Transfer your resource to another registered participant; you lose ownership and access unless granted again."""
    with transaction(True) as c:
        scope,actor=principal(c)
        return change_access(c,scope,actor,resource_id,participant,"transfer")

def list_activity(resource_id: str, before: int | None=None) -> list[dict]:
    """As resource owner or assigner, inspect up to 50 recent audit events; use the oldest seq as before for more."""
    with transaction() as c:
        scope,actor=principal(c)
        require_access_manager(c,scope,resource_id,actor)
        return [dict(r)|{"detail":json.loads(r["detail"])} for r in c.execute("SELECT * FROM shared_activity WHERE resource_id=? AND (? IS NULL OR seq<?) ORDER BY seq DESC LIMIT 50",(resource_id,before,before))]

def check_storage(c,scope):
    versions=c.execute("SELECT coalesce(sum(length(CAST(v.value AS BLOB))),0) FROM shared_versions v JOIN shared_resources r ON r.id=v.resource_id WHERE r.workspace=?",(scope,)).fetchone()[0]
    records=c.execute("SELECT coalesce(sum(length(CAST(v.value AS BLOB))),0) FROM shared_records v JOIN shared_resources r ON r.id=v.resource_id WHERE r.workspace=?",(scope,)).fetchone()[0]
    scripts=c.execute("SELECT coalesce(sum(length(CAST(s.manifest AS BLOB))+length(CAST(s.binding_revisions AS BLOB))),0) FROM artifact_scripts s JOIN shared_resources r ON r.id=s.artifact_id WHERE r.workspace=?",(scope,)).fetchone()[0]
    proposals=c.execute("SELECT coalesce(sum(length(CAST(p.manifest AS BLOB))+length(CAST(p.binding_revisions AS BLOB))),0) FROM artifact_script_proposals p JOIN shared_resources r ON r.id=p.artifact_id WHERE r.workspace=?",(scope,)).fetchone()[0]
    if versions+records+scripts+proposals>100*1024*1024: raise ValueError("Workspace data storage limit reached")

def write_version(c,r,actor,raw,expected_version):
    if expected_version != r["version"]: raise ValueError("Version conflict; read latest version before editing")
    v=r["version"]+1
    c.execute("INSERT INTO shared_versions(resource_id,version,author,value) VALUES(?,?,?,?)",(r["id"],v,actor,raw))
    c.execute("UPDATE shared_resources SET version=? WHERE id=?",(v,r["id"]))
    c.execute("DELETE FROM shared_versions WHERE resource_id=? AND version<=?",(r["id"],v-HISTORY))
    check_storage(c,r["workspace"])
    audit(c,r,actor,"version_updated",{"version":v})
    return {"id":r["id"],"version":v}

def read_version(c,r,role,version):
    row=c.execute("SELECT version,author,value,created FROM shared_versions WHERE resource_id=? AND version=?",(r["id"],r["version"] if version is None else version)).fetchone()
    if not row and (version is not None or r["version"]!=0): raise ValueError("Version not available")
    return public(r,role)|{"revision":dict(row)|{"value":clean(json.loads(row["value"]))} if row else None}

def get_channel(channel_id: str, version: int | None=None) -> dict:
    """Read an accessible channel's latest snapshot or collection metadata. Optionally read a retained snapshot version."""
    with transaction() as c:
        scope,actor=principal(c)
        r=require(c,scope,channel_id,actor,1,"channel")
        role=effective(c,r,actor)
        if r["mode"]=="collection":
            if version is not None: raise ValueError("Collections use list_channel_records")
            return public(r,role)|contracts.current(c,channel_id)
        return read_version(c,r,role,version)|contracts.current(c,channel_id)

def get_channel_schema(channel_id: str, schema_version: int | None=None) -> dict:
    """Read the current or a retained channel schema revision, bindable scalar paths and revision list. Viewer access required. Schema version 0 means flexible JSON before any schema changes."""
    with transaction() as c:
        scope,actor=principal(c)
        require(c,scope,channel_id,actor,1,"channel")
        return contracts.current(c,channel_id,schema_version)|{"history":contracts.revision_list(c,channel_id)}

def _set_schema(c,r,actor,schema,expected_schema_version,admin=False):
    if r["kind"]!="channel": raise ValueError("Schema is only available for channels")
    state,changed=contracts.change(c,r,schema,expected_schema_version)
    if changed:
        audit(c,r,actor,"schema_updated",{"schema_version":state["schema_version"],"enforced":schema is not None},admin)
    return state

def set_channel_schema(channel_id: str, schema: dict[str,Any] | None, expected_schema_version: int) -> dict:
    """Channel owner only: define or change optional JSON Schema (null disables it). Read get_channel_schema first and use its schema_version. Existing live data and active artifact mappings must remain compatible."""
    with transaction(True) as c:
        scope,actor=principal(c)
        return _set_schema(c,require(c,scope,channel_id,actor,4,"channel"),actor,schema,expected_schema_version)

def admin_set_schema(scope,channel_id,schema,expected_schema_version):
    with transaction(True) as c:
        return _set_schema(c,resource(c,scope,channel_id),scope,schema,expected_schema_version,True)

def publish_channel(channel_id: str, value: Any, expected_version: int) -> dict:
    """Publish JSON snapshot using the last observed version (0 for empty). Contributor or higher required."""
    reject(value)
    raw=encode(value)
    with transaction(True) as c:
        scope,actor=principal(c)
        r=require(c,scope,channel_id,actor,2,"channel")
        if r["mode"]!="snapshot": raise ValueError("Use publish_channel_records for collections")
        contracts.validate(contracts.validator(contracts.current(c,channel_id)["schema"]),value)
        return write_version(c,r,actor,raw,expected_version)

def publish_channel_records(channel_id: str, records: dict[str, Any], idempotency_key: str) -> dict:
    """Atomically upsert up to 50 collection records keyed by stable source ID. Keys are isolated by authenticated producer. Reuse the same idempotency key only for an identical batch."""
    if not 1<=len(records)<=50 or not 1<=len(idempotency_key)<=128 or any(not 1<=len(k)<=200 for k in records):
        raise ValueError("Invalid batch size, record key or idempotency key")
    reject(records)
    raw=encode(records)
    fingerprint=hashlib.sha256(raw.encode()).hexdigest()
    with transaction(True) as c:
        scope,actor=principal(c)
        r=require(c,scope,channel_id,actor,2,"channel")
        if r["mode"]!="collection": raise ValueError("Not a collection channel")
        c.execute("INSERT OR IGNORE INTO shared_producer_ids VALUES (?,?,?)",(scope,actor,str(uuid.uuid4())))
        producer_id=c.execute("SELECT id FROM shared_producer_ids WHERE workspace=? AND participant=?",(scope,actor)).fetchone()[0]
        old=c.execute("SELECT fingerprint,version FROM shared_operations WHERE resource_id=? AND actor=? AND operation_key=?",(channel_id,producer_id,idempotency_key)).fetchone()
        if old:
            if old["fingerprint"]!=fingerprint: raise ValueError("Idempotency key conflict")
            return {"id":channel_id,"version":old["version"],"replayed":True}
        if c.execute("SELECT count(*) FROM shared_operations WHERE resource_id=?",(channel_id,)).fetchone()[0]>=MAX_OPERATIONS: raise ValueError("Collection operation limit reached")
        validator=contracts.validator(contracts.current(c,channel_id)["schema"])
        for value in records.values(): contracts.validate(validator,value)
        v=r["version"]+1
        # Individual sequence values keep incremental pagination unambiguous.
        for key,value in records.items():
            c.execute("INSERT INTO shared_records VALUES(?,?,?,?,?,?) ON CONFLICT(resource_id,producer_id,source_key) DO UPDATE SET value=excluded.value,version=excluded.version",(channel_id,producer_id,actor,key,encode(value),v))
            v+=1
        v-=1
        stats=c.execute("SELECT count(*),coalesce(sum(length(CAST(value AS BLOB))),0) FROM shared_records WHERE resource_id=?",(channel_id,)).fetchone()
        if stats[0]>MAX_RECORDS or stats[1]>10*1024*1024: raise ValueError("Collection storage limit reached")
        c.execute("UPDATE shared_resources SET version=? WHERE id=?",(v,channel_id))
        c.execute("INSERT INTO shared_operations VALUES(?,?,?,?,?)",(channel_id,producer_id,idempotency_key,fingerprint,v))
        check_storage(c,scope)
        audit(c,r,actor,"records_published",{"count":len(records),"version":v})
        return {"id":channel_id,"version":v,"replayed":False}

def list_channel_records(channel_id: str, after: int=0, limit: int=20) -> dict:
    """Read current collection records incrementally (cursor starts at 0). Use next_cursor for another page; no AI polling required."""
    if after<0 or not 1<=limit<=50: raise ValueError("Invalid cursor or limit")
    with transaction() as c:
        scope,actor=principal(c)
        r=require(c,scope,channel_id,actor,1,"channel")
        if r["mode"]!="collection": raise ValueError("Not a collection channel")
        rows=[]
        size=0
        for row in c.execute("SELECT producer,producer_id,source_key,value,version FROM shared_records WHERE resource_id=? AND version>? ORDER BY version LIMIT ?",(channel_id,after,limit+1)):
            size+=len(row["value"].encode())
            if len(rows)>=limit or (rows and size>MAX_VALUE): break
            rows.append(dict(row)|{"value":clean(json.loads(row["value"]))})
        cursor=rows[-1]["version"] if rows else after
        return {"records":rows,"next_cursor":cursor,"has_more":cursor<r["version"],"version":r["version"]}

def get_artifact(artifact_id: str, version: int | None=None) -> dict:
    """Read authorized artifact source and its current or retained revision. Original source is returned as text; approved live projections use get_artifact_data. For an explicitly requested Muse iOS widget integration, read get_muse_widget_guidance first."""
    with transaction() as c:
        scope,actor=principal(c)
        r=require(c,scope,artifact_id,actor,1,"artifact")
        return read_version(c,r,effective(c,r,actor),version)

def update_artifact(artifact_id: str, html: str, expected_version: int) -> dict:
    """Save a new HTML source revision as an editor or owner. Use expected_version to avoid overwriting another agent's changes. The native view updates automatically. Use declarative HTML/CSS (no custom scripts or direct external resource loads) and data-tayori-text / data-tayori-repeat for live projections. Default to responsive dashboard layouts: fluid width, mobile-first grid/flex with wrapping, readable text, flexible images, and media queries when needed. Fill the available viewport in fullscreen, avoid fixed-width/fixed-height outer canvases and page-level horizontal overflow, and keep content scrollable vertically. Preserve intentional fixed-size designs when explicitly requested. Keep live business data in channels rather than HTML. Use HTTPS anchors with href for static links or data-tayori-href-field for projected permalink fields (item.permalink in repeats); links open in independent tabs. For authorized public raster image URLs use data-tayori-thumbnail or project a URL via data-tayori-thumbnail-field (item.thumbnail_url in repeats); private/durable images require linked attachments. Inspect bindings and actions before saving and verify approved projections with get_artifact_data afterwards; report missing or pending bindings instead of substituting static data."""
    reject(html)
    raw=encode(html)
    with transaction(True) as c:
        scope,actor=principal(c)
        artifact=require(c,scope,artifact_id,actor,3,"artifact")
        result=write_version(c,artifact,actor,raw,expected_version)
        from ..artifacts.guidance import binding_warnings
        from ..artifacts import bindings, actions
        data_status={}
        for binding in c.execute("SELECT * FROM artifact_bindings WHERE artifact_id=?", (artifact_id,)):
            channel=resource(c,scope,binding["channel_id"])
            data_status[binding["alias"]]="approved" if bindings.available(c,artifact,channel,binding) else "unavailable"
        action_status={}
        for action in c.execute("SELECT * FROM artifact_actions WHERE artifact_id=?", (artifact_id,)):
            a,i,o=actions.parties(c,scope,action)
            action_status[action["alias"]]="approved" if actions.available(c,a,i,o,action) else "unavailable"
        warnings=binding_warnings(html,data_status,action_status)
        if warnings:
            result["warnings"]=warnings
        return result

def _delete_resource(c,r,actor,admin=False):
    """Delete only the selected resource. A hub is a grouping, not a data owner."""
    rid=r["id"]
    detached=0
    if r["kind"]=="hub":
        children=c.execute("SELECT * FROM shared_resources WHERE workspace=? AND hub_id=? AND kind='channel'",(r["workspace"],rid)).fetchall()
        for child in children:
            c.execute("UPDATE shared_resources SET hub_id=NULL WHERE id=?",(child["id"],))
            audit(c,child,actor,"hub_detached",{},admin)
        detached=len(children)
    # These legacy tables have no cascading foreign keys. Clean them atomically.
    # Original attachments, other resources, and their ACLs are deliberately retained.
    c.execute("DELETE FROM artifact_bindings WHERE artifact_id=? OR channel_id=?",(rid,rid))
    c.execute("DELETE FROM artifact_actions WHERE artifact_id=? OR input_channel_id=? OR output_channel_id=?",(rid,rid,rid))
    c.execute("DELETE FROM artifact_images WHERE artifact_id=?",(rid,))
    c.execute("DELETE FROM artifact_scripts WHERE artifact_id=?",(rid,))
    c.execute("DELETE FROM artifact_script_proposals WHERE artifact_id=?",(rid,))
    for table in ("shared_grants","shared_activity","shared_versions","shared_records","channel_schema_versions","shared_operations"):
        c.execute(f"DELETE FROM {table} WHERE resource_id=?",(rid,))
    c.execute("DELETE FROM shared_resources WHERE workspace=? AND id=?",(r["workspace"],rid))
    return {"id":rid,"kind":r["kind"],"deleted":True,"detached_channels":detached}


def delete_resource(resource_id: str, confirm: bool) -> dict:
    """Permanently delete a hub, channel or artifact you own, including its permissions and history. Only call when the user explicitly requests deletion and confirms it. Deleting a hub detaches its channels without deleting their data. Original image attachments and other artifacts/channels are preserved. Editors and assigners cannot delete."""
    if not confirm: raise ValueError("Explicit deletion confirmation required")
    with transaction(True) as c:
        scope,actor=principal(c)
        return _delete_resource(c,require(c,scope,resource_id,actor,4),actor)


def admin_delete(scope,rid):
    """The authenticated workspace user can remove resources in their own workspace."""
    with transaction(True) as c:
        return _delete_resource(c,resource(c,scope,rid),scope,True)


def admin_resources(scope):
    with transaction() as c:
        return [{"resource":dict(r),"permissions":permissions(c,r)} |
                ({"contract":contracts.current(c,r["id"]),"schema_history":contracts.revision_list(c,r["id"])} if r["kind"]=="channel" else {})
                for r in c.execute("SELECT * FROM shared_resources WHERE workspace=? ORDER BY kind,title,id",(scope,))]

def admin_change(scope,rid,target,action,role=None):
    with transaction(True) as c:
        return change_access(c,scope,scope,rid,target,action,role,admin=True)

def admin_update_roster(scope,rid,roles,previous):
    """Save changed rows atomically; never overwrite grants changed since the form loaded."""
    with transaction(True) as c:
        r=resource(c,scope,rid)
        if set(roles)!=set(previous): raise ValueError("Invalid roster")
        for target,role in roles.items():
            if role not in (*GRANT_ROLES,"blocked") or previous[target] not in (*GRANT_ROLES,"blocked"):
                raise ValueError("Invalid role")
            if role==previous[target]: continue
            if target==r["owner"] or not registered(c,scope,target): raise ValueError("Participant unavailable or owner changed")
            row=c.execute("SELECT role FROM shared_grants WHERE resource_id=? AND participant=?",(rid,target)).fetchone()
            if (row["role"] if row else "blocked")!=previous[target]:
                raise ValueError("Permissions changed; reload and retry")
            change_access(c,scope,scope,rid,target,"revoke" if role=="blocked" else "grant",role,admin=True)
        return permissions(c,resource(c,scope,rid))


def remove_participant(c,scope,name):
    """Called in the existing participant-removal transaction: prevent name reuse from reclaiming grants or ownership."""
    from ..artifacts.bindings import invalidate
    from ..artifacts.scripts import forget_participant
    forget_participant(c,scope,name)
    c.execute("DELETE FROM shared_producer_ids WHERE workspace=? AND participant=?",(scope,name))
    for r in c.execute("SELECT * FROM shared_resources WHERE workspace=? AND owner=?",(scope,name)).fetchall():
        c.execute("UPDATE shared_resources SET owner=NULL WHERE id=?",(r["id"],))
        invalidate(c,r["id"])
        audit(c,r,scope,"owner_removed",{"target":name},True)
    for r in c.execute("SELECT r.* FROM shared_resources r JOIN shared_grants g ON g.resource_id=r.id WHERE r.workspace=? AND g.participant=?",(scope,name)).fetchall():
        c.execute("DELETE FROM shared_grants WHERE resource_id=? AND participant=?",(r["id"],name))
        invalidate(c,r["id"],name)
        audit(c,r,scope,"participant_removed",{"target":name},True)
