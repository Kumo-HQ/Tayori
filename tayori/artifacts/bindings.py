"""Channel-owner consent and bounded, live, read-only projections.

A binding is a deliberate delegation to all current and future artifact viewers.
It never grants raw channel access. The artifact owner must retain channel read access.
"""
from ..core.inline_binary import clean
import json
import re
from typing import Literal
from ..resources import service as r, contracts

NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,47}\Z")
PATH = re.compile(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+){0,7}\Z")
MAX_BINDINGS = 8
MAX_FIELDS = 8
MAX_ROWS = 20
MAX_STRING_BYTES = 512
MAX_JSON_BYTES = 64 * 1024
MAX_JSON_NODES = 4096
MAX_JSON_DEPTH = 16
MAX_ARTIFACT_JSON_BYTES = 256 * 1024

def valid_name(name):
    return bool(NAME.fullmatch(name)) and name not in ("item","__proto__","constructor","prototype")

def validate(alias, fields, record_limit):
    if not valid_name(alias) or not 1<=len(fields)<=MAX_FIELDS or not 1<=record_limit<=MAX_ROWS:
        raise ValueError("Invalid alias, field count or record limit")
    if any(not valid_name(k) or len(v)>200 or not PATH.fullmatch(v) for k,v in fields.items()):
        raise ValueError("Fields must map safe output names to explicit dot paths")

def entry(c, artifact_id, alias):
    row=c.execute("SELECT * FROM artifact_bindings WHERE artifact_id=? AND alias=?",(artifact_id,alias)).fetchone()
    return dict(row) if row else None

def available(c, a, ch, b):
    return (b["status"]=="approved" and a["owner"] is not None
            and a["owner"]==b["artifact_owner"] and ch["owner"]==b["channel_owner"]
            and ch["owner"] is not None and r.owner_exists(c,a["workspace"],a["owner"])
            and r.owner_exists(c,a["workspace"],ch["owner"])
            and r.LEVEL[r.effective(c,ch,a["owner"])]>=1)

def describe(c,a,ch,b,full=False):
    fields=json.loads(b["fields"])
    contract=contracts.current(c,ch["id"]) if available(c,a,ch,b) else {"schema_version":None,"bindable_fields":{}}
    return {"artifact_id":a["id"],"alias":b["alias"],"revision":b["revision"],
            "status":b["status"] if b["status"]!="approved" or available(c,a,ch,b) else "unavailable",
            "mode":ch["mode"],"output_fields":list(fields),"record_limit":b["record_limit"],
            "schema_version":contract["schema_version"],"output_types":{name:contract["bindable_fields"][path] for name,path in fields.items() if path in contract["bindable_fields"]},
            "admin_managed":bool(b["admin_managed"])} | (
                {"channel_id":ch["id"],"channel_title":ch["title"],"artifact_title":a["title"],
                 "artifact_owner":a["owner"],"channel_owner":ch["owner"],"fields":fields} if full else {})

def bind_artifact_channel(artifact_id: str, alias: str, channel_id: str, fields: dict[str,str], expected_revision: int=0, record_limit: int=10) -> dict:
    """Artifact owner: create/change a binding for all current/future artifact viewers. Explicit output names map to declared scalar dot paths or fields explicitly annotated x-tayori-bind: json, e.g. {"cpu":"system.cpu"}. Requires channel read access. For schema-enforced channels use get_channel_schema and select declared scalar/opt-in structured bindable_fields. Other channel owners must approve the exact proposal. Use expected_revision=0 for new aliases; changes require existing revision."""
    validate(alias,fields,record_limit)
    with r.transaction(True) as c:
        scope,actor=r.principal(c)
        a=r.require(c,scope,artifact_id,actor,4,"artifact")
        ch=r.require(c,scope,channel_id,actor,1,"channel")
        return propose(c,a,ch,actor,alias,fields,expected_revision,record_limit)

def propose(c,a,ch,actor,alias,fields,expected_revision,record_limit,admin=False):
    artifact_id,channel_id=a["id"],ch["id"]
    validate(alias,fields,record_limit)
    contracts.validate_mapping(contracts.current(c,channel_id),fields)
    if not a["owner"] or not ch["owner"] or not r.owner_exists(c,a["workspace"],a["owner"]) or not r.owner_exists(c,a["workspace"],ch["owner"]) or r.LEVEL[r.effective(c,ch,a["owner"])]<1:
        raise ValueError("Artifact owner must have channel read access")
    old=entry(c,artifact_id,alias)
    if (old["revision"] if old else 0)!=expected_revision:
        raise ValueError("Binding revision conflict; list bindings first")
    if old and old["admin_managed"] and not admin:
        raise ValueError("Binding controlled by the Tayori user")
    if not old and c.execute("SELECT count(*) FROM artifact_bindings WHERE artifact_id=?",(artifact_id,)).fetchone()[0]>=MAX_BINDINGS:
        raise ValueError("Artifact binding limit reached")
    if not ch["owner"]: raise ValueError("Channel must have an owner")
    status="approved" if admin or ch["owner"]==actor else "pending"
    c.execute("""INSERT INTO artifact_bindings VALUES(?,?,?,?,?,?,?,?,?,?)
       ON CONFLICT(artifact_id,alias) DO UPDATE SET channel_id=excluded.channel_id,fields=excluded.fields,
       record_limit=excluded.record_limit,revision=excluded.revision,status=excluded.status,
       artifact_owner=excluded.artifact_owner,channel_owner=excluded.channel_owner,admin_managed=excluded.admin_managed""",
       (artifact_id,alias,channel_id,json.dumps(fields,sort_keys=True),record_limit,expected_revision+1,status,a["owner"],ch["owner"],int(admin)))
    r.audit(c,a,actor,"binding_proposed" if status=="pending" else "binding_approved",{"alias":alias,"channel_id":channel_id,"revision":expected_revision+1},admin)
    return describe(c,a,ch,entry(c,artifact_id,alias),True)

def admin_schema_sources(scope,artifact_id):
    """For the authenticated workspace user, discover schema sources eligible for binding."""
    with r.transaction() as c:
        a=r.resource(c,scope,artifact_id)
        if a["kind"]!="artifact" or not a["owner"]: return []
        result=[]
        for ch in c.execute("SELECT * FROM shared_resources WHERE workspace=? AND kind='channel' ORDER BY title,id",(scope,)):
            if not ch["owner"] or r.LEVEL[r.effective(c,ch,a["owner"])]<1: continue
            contract=contracts.current(c,ch["id"])
            if contract["bindable_fields"]:
                result.append({"id":ch["id"],"title":ch["title"],"mode":ch["mode"],"schema_version":contract["schema_version"],"fields":contract["bindable_fields"]})
        return result

def admin_bind_schema(scope,artifact_id,channel_id,alias,fields,schema_version,record_limit=10,expected_revision=0):
    """An explicit user-approved projection; never broadens the artifact owner's source access."""
    with r.transaction(True) as c:
        a=r.resource(c,scope,artifact_id)
        ch=r.resource(c,scope,channel_id)
        if a["kind"]!="artifact" or ch["kind"]!="channel": raise ValueError("Invalid artifact or channel")
        contract=contracts.current(c,channel_id)
        if contract["schema"] is None or contract["schema_version"]!=schema_version:
            raise ValueError("Schema changed; reload the field picker")
        return propose(c,a,ch,scope,alias,fields,expected_revision,record_limit,admin=True)

def list_artifact_bindings(artifact_id: str | None=None, channel_id: str | None=None) -> list[dict]:
    """Inspect bindings accessible to you. Artifact viewers see aliases and projected field names; channel owners can list incoming proposals by channel_id and review their exact field mappings."""
    if not artifact_id and not channel_id: raise ValueError("Provide artifact_id or channel_id")
    with r.transaction() as c:
        scope,actor=r.principal(c)
        if artifact_id: r.require(c,scope,artifact_id,actor,1,"artifact")
        if channel_id: r.require(c,scope,channel_id,actor,4,"channel")
        return [describe(c,a,ch,b,actor in (a["owner"],ch["owner"])) for b in
                c.execute("""SELECT b.* FROM artifact_bindings b JOIN shared_resources a ON a.id=b.artifact_id
                WHERE a.workspace=? AND (? IS NULL OR b.artifact_id=?) AND (? IS NULL OR b.channel_id=?)
                ORDER BY b.artifact_id,b.alias""",(scope,artifact_id,artifact_id,channel_id,channel_id))
                if (a:=r.resource(c,scope,b["artifact_id"])) and (ch:=r.resource(c,scope,b["channel_id"]))]

def change(c,scope,actor,artifact_id,alias,expected_revision,action,admin=False):
    a=r.resource(c,scope,artifact_id)
    b=entry(c,artifact_id,alias)
    if a["kind"]!="artifact" or not b: raise ValueError("Binding not found or not accessible")
    ch=r.resource(c,scope,b["channel_id"])
    if not admin and (actor!=ch["owner"] if action=="approve" else actor not in (a["owner"],ch["owner"])):
        raise ValueError("Binding not found or not accessible")
    if b["revision"]!=expected_revision: raise ValueError("Binding revision conflict; list bindings first")
    if admin and action=="unlock":
        if b["status"]!="revoked" or not b["admin_managed"]: raise ValueError("Only revoked user-managed bindings can be unlocked")
        c.execute("UPDATE artifact_bindings SET admin_managed=0,revision=revision+1 WHERE artifact_id=? AND alias=?",(artifact_id,alias))
        r.audit(c,a,actor,"binding_unlocked",{"alias":alias},True)
        return describe(c,a,ch,entry(c,artifact_id,alias),True)
    if action not in ("approve","revoke"): raise ValueError("Invalid binding action")
    if action=="approve":
        contracts.validate_mapping(contracts.current(c,ch["id"]),json.loads(b["fields"]))
        if b["admin_managed"] and not admin: raise ValueError("Binding controlled by the Tayori user")
        # Never silently reactivate a revoked proposal or consent for a different owner.
        if b["status"]!="pending" or a["owner"]!=b["artifact_owner"] or ch["owner"]!=b["channel_owner"] or not a["owner"] or not ch["owner"] or not r.owner_exists(c,scope,a["owner"]) or not r.owner_exists(c,scope,ch["owner"]) or r.LEVEL[r.effective(c,ch,a["owner"])]<1:
            raise ValueError("Binding must be pending and the artifact owner must retain channel read access")
    status="approved" if action=="approve" else "revoked"
    c.execute("""UPDATE artifact_bindings SET status=?,revision=revision+1,artifact_owner=?,channel_owner=?,
                 admin_managed=? WHERE artifact_id=? AND alias=?""",
              (status,a["owner"],ch["owner"],int(admin or b["admin_managed"]),artifact_id,alias))
    r.audit(c,a,actor,"binding_"+status,{"alias":alias,"channel_id":ch["id"],"revision":expected_revision+1},admin)
    return describe(c,a,ch,entry(c,artifact_id,alias),True)

def approve_artifact_binding(artifact_id: str, alias: str, expected_revision: int) -> dict:
    """Channel owner: approve the exact pending projection for all current/future viewers of this artifact. Inspect list_artifact_bindings(channel_id=...) first. No raw channel grant is created."""
    with r.transaction(True) as c:
        scope,actor=r.principal(c)
        return change(c,scope,actor,artifact_id,alias,expected_revision,"approve")

def revoke_artifact_binding(artifact_id: str, alias: str, expected_revision: int) -> dict:
    """Artifact or channel owner: stop serving a binding immediately. Future projections require a new proposal and approval."""
    with r.transaction(True) as c:
        scope,actor=r.principal(c)
        return change(c,scope,actor,artifact_id,alias,expected_revision,"revoke")

def invalidate(c, rid, target=None):
    """Invalidate consent in the same transaction as ownership or source-read revocation."""
    from .actions import invalidate as invalidate_actions
    invalidate_actions(c,rid,target)
    if target is None:
        from .scripts import invalidate as invalidate_scripts
        invalidate_scripts(c,rid)
        c.execute("UPDATE artifact_bindings SET status='revoked',revision=revision+1 WHERE status!='revoked' AND (artifact_id=? OR channel_id=?)",(rid,rid))
    else:
        from .scripts import invalidate_editor
        invalidate_editor(c,rid,target)
        c.execute("UPDATE artifact_bindings SET status='revoked',revision=revision+1 WHERE status!='revoked' AND channel_id=? AND artifact_owner=?",(rid,target))

def bounded_json(value,budget):
    """A marked JSON field is disclosed whole or null, never truncated.

    Do not let large/overdeep values, encoded binaries or prototype-polluting
    keys enter browser-facing structured data. Bound aggregate JSON per artifact.
    """
    if not isinstance(value,(dict,list)):
        return None
    stack=[(value,0)]
    nodes=0
    while stack:
        node,depth=stack.pop()
        nodes+=1
        if depth>MAX_JSON_DEPTH or nodes>MAX_JSON_NODES:
            return None
        if isinstance(node,dict):
            if any(k in ("__proto__","constructor","prototype") for k in node):
                return None
            if len(node)>MAX_JSON_NODES:
                return None
            stack.extend((v,depth+1) for v in node.values())
        elif isinstance(node,list):
            if len(node)>MAX_JSON_NODES:
                return None
            stack.extend((v,depth+1) for v in node)
    try:
        if clean(value)!=value:
            return None
        encoded=json.dumps(value,ensure_ascii=False,allow_nan=False,separators=(",",":")).encode("utf-8")
        if len(encoded)>MAX_JSON_BYTES or len(encoded)>budget[0]:
            return None
        budget[0]-=len(encoded)
        return value
    except (ValueError,TypeError,UnicodeError,OverflowError,RecursionError):
        return None


def project(value, fields, contract=None, budget=None):
    contract=contract or {}
    budget=budget if budget is not None else [MAX_ARTIFACT_JSON_BYTES]
    result={}
    for name,path in fields.items():
        original=value
        for part in path.split("."):
            original=original.get(part) if isinstance(original,dict) else None
        if contract.get(path)==["json"]:
            result[name]=bounded_json(original,budget)
            continue
        current=clean(original) if original is None or type(original) in (str,int,float,bool) else None
        if isinstance(current,str) and len(current.encode("utf-8"))>MAX_STRING_BYTES:
            current=current.encode("utf-8")[:MAX_STRING_BYTES].decode("utf-8","ignore")+"…"
        result[name]=current if current is None or type(current) in (str,int,float,bool) else None
    return result

def data(c,a):
    result={}
    budget=[MAX_ARTIFACT_JSON_BYTES]
    for b in c.execute("SELECT * FROM artifact_bindings WHERE artifact_id=? ORDER BY alias",(a["id"],)):
        ch=r.resource(c,a["workspace"],b["channel_id"])
        if not available(c,a,ch,b):
            result[b["alias"]]={"status":"unavailable","data":None}
            continue
        fields=json.loads(b["fields"])
        bindable=contracts.current(c,ch["id"])["bindable_fields"]
        if ch["mode"]=="collection":
            values=[project(json.loads(row["value"]),fields,bindable,budget) for row in c.execute(
                "SELECT value FROM shared_records WHERE resource_id=? ORDER BY version DESC LIMIT ?",(ch["id"],b["record_limit"]))]
            value={"items":values}
        else:
            row=c.execute("SELECT value FROM shared_versions WHERE resource_id=? AND version=?",(ch["id"],ch["version"])).fetchone()
            value=project(json.loads(row["value"]),fields,bindable,budget) if row else None
        result[b["alias"]]={"status":"ready" if ch["version"] else "empty","version":ch["version"],"data":value}
    return result

def get_artifact_data(artifact_id: str) -> dict:
    """Read only the approved live projections of an artifact you can view. This does not give you access to the underlying channels."""
    with r.transaction() as c:
        scope,actor=r.principal(c)
        a=r.require(c,scope,artifact_id,actor,1,"artifact")
        return {"artifact_id":a["id"],"version":a["version"],"bindings":data(c,a)}

def admin_bindings(scope,artifact_id):
    with r.transaction() as c:
        a=r.resource(c,scope,artifact_id)
        if a["kind"]!="artifact": raise ValueError("Not an artifact")
        return [describe(c,a,r.resource(c,scope,b["channel_id"]),b,True) for b in c.execute("SELECT * FROM artifact_bindings WHERE artifact_id=? ORDER BY alias",(artifact_id,))]

def admin_change(scope,artifact_id,alias,revision,action):
    with r.transaction(True) as c:
        return change(c,scope,scope,artifact_id,alias,revision,action,admin=True)
