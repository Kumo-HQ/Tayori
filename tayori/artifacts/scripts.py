"""Permission-scoped, pinned browser scripts for isolated artifact widgets.

Registration grants no network access to the backend. The renderer enforces
the declared browser origins in the widget's separate sandbox.
"""
import base64
import ipaddress
import json
import re
import uuid
from urllib.parse import urlsplit
from typing import Literal
from typing_extensions import TypedDict

from ..core.inline_binary import reject
from ..resources import service as r
from . import bindings

MAX_SCRIPTS = 8
MAX_PENDING_PROPOSALS = 8
MAX_PROPOSAL_HISTORY = 24
MAX_LIBRARIES = 8
MAX_ORIGINS = 8
MAX_DATA_FIELDS = 8
MAX_SCRIPT_BYTES = 32 * 1024
MAX_WIDGET_DATA_BYTES = 128 * 1024
HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z", re.ASCII)
SAFE_PATH = re.compile(r"/[-A-Za-z0-9._~@+/]+\Z", re.ASCII)
SRI = re.compile(r"(sha256|sha384|sha512)-([A-Za-z0-9+/]+={0,2})\Z", re.ASCII)
DANGEROUS_TAG = re.compile(r"</?script|<!--", re.IGNORECASE)
class Library(TypedDict):
    url: str
    integrity: str
    type: Literal["classic","module"]


INTERNAL_SUFFIXES = {"localhost", "local", "internal", "lan", "home", "test", "invalid", "example", "onion"}


def public_url(value, origin_only=False):
    """Conservative HTTPS DNS names, no literal IPs, credentials or URL parameters.

    This is URL syntax validation, not DNS resolution. The files are requested
    by the isolated browser, never an arbitrary backend proxy.
    """
    if not isinstance(value,str) or len(value)>2048 or any(ord(c)<=32 or ord(c)>=127 for c in value) or "\\" in value:
        raise ValueError("Expected an explicit public HTTPS URL")
    try:
        p=urlsplit(value)
        host=p.hostname
        port=p.port
        # Reject credentials, query, fragment, ambiguous host and all alternate ports.
        if p.scheme!="https" or p.username is not None or p.password is not None or port not in (None,443):
            raise ValueError()
        if any(x in value for x in ("?", "#")) or not host or len(host)>253:
            raise ValueError()
        labels=host.split(".")
        if len(labels)<2 or any(not HOST_LABEL.fullmatch(x) for x in labels) or labels[-1] in INTERNAL_SUFFIXES or not labels[-1][0].isalpha():
            raise ValueError()
        # Explicit IP literals cannot be approved, including numeric aliases.
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            raise ValueError()
        if p.netloc.lower() not in (host,host+":443"):
            raise ValueError()
        if origin_only:
            if p.path not in ("","/"):
                raise ValueError()
            return "https://"+host
        # CSP path source tokens must be unambiguous. Directory/wildcard/traversal
        # sources are not pinned scripts and cannot be registered.
        if not SAFE_PATH.fullmatch(p.path) or p.path.endswith("/") or any(x in (".","..","") for x in p.path[1:].split("/")):
            raise ValueError()
        return "https://"+host+p.path
    except (ValueError,UnicodeError):
        raise ValueError("Expected an explicit public HTTPS origin" if origin_only else "Expected an exact public HTTPS library file URL") from None


def integrity(value):
    match=SRI.fullmatch(value) if isinstance(value,str) else None
    if not match:
        raise ValueError("Each library needs an explicit SHA-256, SHA-384 or SHA-512 SRI digest")
    try:
        raw=base64.b64decode(match[2],validate=True)
        if len(raw)!={"sha256":32,"sha384":48,"sha512":64}[match[1]] or base64.b64encode(raw).decode()!=match[2]:
            raise ValueError()
    except (ValueError,UnicodeError):
        raise ValueError("Invalid library SRI digest") from None
    return value


def normalize(alias,libraries,script,data_fields,asset_origins):
    if not isinstance(alias,str) or not bindings.valid_name(alias):
        raise ValueError("Invalid script alias")
    if not isinstance(libraries,list) or len(libraries)>MAX_LIBRARIES:
        raise ValueError("A widget supports up to eight pinned libraries")
    normalized=[]
    for lib in libraries:
        if not isinstance(lib,dict) or set(lib)!={"url","integrity","type"} or lib.get("type") not in ("classic","module"):
            raise ValueError("Each library must specify url, integrity and type (classic or module)")
        normalized.append(dict(url=public_url(lib["url"]),integrity=integrity(lib["integrity"]),type=lib["type"]))
    if len({x["url"] for x in normalized})!=len(normalized):
        raise ValueError("Duplicate library URL")
    if not isinstance(script,str):
        raise ValueError("Script source must be text")
    try:
        size=len(script.encode("utf-8"))
    except UnicodeError:
        raise ValueError("Invalid script source encoding") from None
    if size>MAX_SCRIPT_BYTES or "\x00" in script or DANGEROUS_TAG.search(script):
        raise ValueError("Script source must be at most 32 KiB and contain no literal HTML script tags or comment openings")
    reject(script)
    if not script.strip() and not normalized:
        raise ValueError("Configure a script or at least one pinned library")
    if not isinstance(asset_origins,list) or len(asset_origins)>MAX_ORIGINS:
        raise ValueError("Use at most eight explicit public asset origins")
    origins=sorted(set(public_url(x,origin_only=True) for x in asset_origins))
    if not isinstance(data_fields,dict) or len(data_fields)>MAX_DATA_FIELDS:
        raise ValueError("Select up to eight named projected fields")
    for key,path in data_fields.items():
        parts=path.split(".") if isinstance(path,str) else []
        if not isinstance(key,str) or not bindings.valid_name(key) or len(parts)!=2 or any(not bindings.valid_name(x) for x in parts):
            raise ValueError("Script data must map safe names to approved bindingAlias.outputField paths")
    return {"libraries":normalized,"script":script,"data_fields":data_fields,"asset_origins":origins}


def entry(c,artifact_id,alias):
    row=c.execute("SELECT * FROM artifact_scripts WHERE artifact_id=? AND alias=?",(artifact_id,alias)).fetchone()
    return dict(row) if row else None


def binding_matches(c,a,path,revision=None):
    alias,field=path.split(".")
    record=bindings.entry(c,a["id"],alias)
    if not record or (revision is not None and (record["revision"]!=revision["revision"] or record["channel_id"]!=revision["channel_id"])):
        return None
    try:
        channel=r.resource(c,a["workspace"],record["channel_id"])
    except ValueError:
        return None
    if not bindings.available(c,a,channel,record):
        return None
    if channel["mode"]=="collection":
        if field!="items":
            return None
    elif field not in json.loads(record["fields"]):
        return None
    return record


def describe(c,a,row,include_source=True):
    manifest=json.loads(row["manifest"])
    active=(not row["revoked"] and a["owner"] is not None and a["owner"]==row["artifact_owner"]
            and r.owner_exists(c,a["workspace"],a["owner"]))
    if active and row["editor_actor"] is not None:
        active=(r.owner_exists(c,a["workspace"],row["editor_actor"]) and
                r.LEVEL[r.effective(c,a,row["editor_actor"])]>=3)
    pins=json.loads(row["binding_revisions"])
    active_fields={name:path for name,path in manifest["data_fields"].items()
                   if active and binding_matches(c,a,path,pins[name]) is not None}
    result={"alias":row["alias"],"revision":row["revision"],"status":"active" if active else "revoked",
            "libraries":manifest["libraries"],"asset_origins":manifest["asset_origins"],
            "data_fields":manifest["data_fields"],"active_data_fields":active_fields,
            "admin_managed":bool(row["admin_managed"]),"editor_actor":row["editor_actor"]}
    if include_source:
        result["script"]=manifest["script"]
    return result


def resolve(c,a,alias):
    """Read current active registration, retaining exact consent revision pins."""
    row=entry(c,a["id"],alias)
    if a["kind"]!="artifact" or not row:
        return None
    result=describe(c,a,row)
    return result if result["status"]=="active" else None


def active(c,a):
    """All active manifests, for the trusted widget renderer only."""
    return {row["alias"]:item for row in c.execute("SELECT alias FROM artifact_scripts WHERE artifact_id=? ORDER BY alias",(a["id"],))
            if (item:=resolve(c,a,row["alias"])) is not None}


def project_data(record,projections):
    """Only the manifest's explicitly selected and still-approved output values.

    Missing/revoked fields become null. No raw channel, unrelated values, action
    controls, or other runtime metadata is sent into the separate script widget.
    """
    result={}
    budget=MAX_WIDGET_DATA_BYTES
    for name,path in record["data_fields"].items():
        result[name]=None
        if record["active_data_fields"].get(name)!=path:
            continue
        alias,field=path.split(".")
        projection=projections.get(alias)
        if not projection or projection.get("status")!="ready" or not isinstance(projection.get("data"),dict):
            continue
        value=projection["data"].get(field)
        try:
            raw=json.dumps(value,ensure_ascii=False,allow_nan=False,separators=(",",":")).encode("utf-8")
            if len(raw)<=budget:
                result[name]=value
                budget-=len(raw)
        except (TypeError,ValueError,OverflowError,RecursionError,UnicodeError):
            pass
    return result


def _pins(c,a,manifest):
    pins={}
    for name,path in manifest["data_fields"].items():
        binding=binding_matches(c,a,path)
        if not binding:
            raise ValueError("Script data must reference currently approved projection fields")
        pins[name]={"revision":binding["revision"],"channel_id":binding["channel_id"]}
    return pins


def _set(c,a,actor,alias,libraries,script,data_fields,asset_origins,expected_revision,admin=False):
    if a["kind"]!="artifact" or not a["owner"] or not r.owner_exists(c,a["workspace"],a["owner"]):
        raise ValueError("Artifact owner unavailable")
    manifest=normalize(alias,libraries,script,data_fields,asset_origins)
    delegated=not admin and actor!=a["owner"]
    if delegated and manifest["data_fields"]:
        raise ValueError("Editor scripts cannot access projected data; submit an owner approval proposal")
    old=entry(c,a["id"],alias)
    if (old["revision"] if old else 0)!=expected_revision:
        raise ValueError("Script revision conflict; list scripts first")
    if old and old["admin_managed"] and not admin:
        raise ValueError("Script controlled by the Tayori user")
    if delegated and old and (old["editor_actor"]!=actor or old["artifact_owner"]!=a["owner"] or
                             json.loads(old["manifest"])["data_fields"]):
        raise ValueError("Editor may only modify their own directly registered data-free script")
    pins=_pins(c,a,manifest)
    if not old and c.execute("SELECT count(*) FROM artifact_scripts WHERE artifact_id=?",(a["id"],)).fetchone()[0]>=MAX_SCRIPTS:
        raise ValueError("Artifact script limit reached")
    revision=expected_revision+1
    c.execute("""INSERT INTO artifact_scripts(artifact_id,alias,revision,artifact_owner,manifest,binding_revisions,revoked,admin_managed,editor_actor)
        VALUES(?,?,?,?,?,?,0,?,?)
        ON CONFLICT(artifact_id,alias) DO UPDATE SET revision=excluded.revision,artifact_owner=excluded.artifact_owner,
        manifest=excluded.manifest,binding_revisions=excluded.binding_revisions,revoked=0,admin_managed=excluded.admin_managed,editor_actor=excluded.editor_actor""",
        (a["id"],alias,revision,a["owner"],json.dumps(manifest,ensure_ascii=False,sort_keys=True),
         json.dumps(pins,sort_keys=True),int(admin),actor if delegated else None))
    r.check_storage(c,a["workspace"])
    r.audit(c,a,actor,"script_registered",{"alias":alias,"revision":revision,
        "library_urls":[x["url"] for x in manifest["libraries"]],"asset_origins":manifest["asset_origins"],
        "data_fields":manifest["data_fields"]},admin)
    return describe(c,a,entry(c,a["id"],alias))


def set_artifact_script(artifact_id: str, alias: str, libraries: list[Library], script: str,
                        data_fields: dict[str,str], asset_origins: list[str], expected_revision: int=0) -> dict:
    """Artifact editor/assigner may directly register or edit their own data-free script (data_fields={}); owner only for data-bearing or other owner-approved registrations. Register browser code and integrity-pinned libraries with exact public HTTPS URLs, browser asset origins, and approved data field mappings. The selected data can be sent by the script to these origins; verify authorization. No backend URL download. The isolated widget is rendered by a declarative script alias. For edits, supply the current script revision."""
    with r.transaction(True) as c:
        scope,actor=r.principal(c)
        a=r.require(c,scope,artifact_id,actor,3,"artifact")
        return _set(c,a,actor,alias,libraries,script,data_fields,asset_origins,expected_revision)


def admin_set(scope,artifact_id,alias,libraries,script,data_fields,asset_origins,expected_revision=0):
    with r.transaction(True) as c:
        a=r.resource(c,scope,artifact_id)
        return _set(c,a,scope,alias,libraries,script,data_fields,asset_origins,expected_revision,admin=True)


def _revoke(c,a,actor,alias,expected_revision,admin=False):
    row=entry(c,a["id"],alias)
    if a["kind"]!="artifact" or not row:
        raise ValueError("Script not found or not accessible")
    if row["revision"]!=expected_revision:
        raise ValueError("Script revision conflict; list scripts first")
    if row["admin_managed"] and not admin:
        raise ValueError("Script controlled by the Tayori user")
    if not admin and actor!=a["owner"] and (row["editor_actor"]!=actor or
                                            json.loads(row["manifest"])["data_fields"]):
        raise ValueError("Editor may only revoke their own directly registered data-free script")
    if not row["revoked"] or (row["editor_actor"] is not None and (admin or actor==a["owner"])):
        c.execute("UPDATE artifact_scripts SET revoked=1,revision=revision+1,editor_actor=? WHERE artifact_id=? AND alias=?",
                  (None if admin or actor==a["owner"] else row["editor_actor"],a["id"],alias))
        r.audit(c,a,actor,"script_revoked",{"alias":alias,"revision":expected_revision+1},admin)
    return describe(c,a,entry(c,a["id"],alias))


def revoke_artifact_script(artifact_id: str, alias: str, expected_revision: int) -> dict:
    """Artifact owner or the editor/assigner who directly registered their own data-free script: revoke a registered script. The widget stops receiving code and selected data."""
    with r.transaction(True) as c:
        scope,actor=r.principal(c)
        return _revoke(c,r.require(c,scope,artifact_id,actor,3,"artifact"),actor,alias,expected_revision)


def admin_revoke(scope,artifact_id,alias,expected_revision):
    with r.transaction(True) as c:
        return _revoke(c,r.resource(c,scope,artifact_id),scope,alias,expected_revision,admin=True)


def list_artifact_scripts(artifact_id: str) -> dict:
    """Read generic script-widget capability and registrations for an artifact you may view. Source is returned only to its owner or the editor who directly registered that script; viewers receive metadata, not other code."""
    with r.transaction() as c:
        scope,actor=r.principal(c)
        a=r.require(c,scope,artifact_id,actor,1,"artifact")
        return {"artifact_id":artifact_id,"capability":"sandboxed_artifact_scripts_v1","direct_editor_data_free":True,
                "scripts":[describe(c,a,dict(row),actor==a["owner"] or (row["editor_actor"]==actor and r.LEVEL[r.effective(c,a,actor)]>=3)) for row in c.execute(
                    "SELECT * FROM artifact_scripts WHERE artifact_id=? ORDER BY alias",(artifact_id,))]}


def admin_list(scope,artifact_id):
    with r.transaction() as c:
        a=r.resource(c,scope,artifact_id)
        if a["kind"]!="artifact":
            raise ValueError("Not an artifact")
        return [describe(c,a,dict(row)) for row in c.execute(
            "SELECT * FROM artifact_scripts WHERE artifact_id=? ORDER BY alias",(artifact_id,))]


def invalidate_editor(c,rid,actor):
    """Revoke direct scripts when their editor loses edit access. Regrant is inert."""
    c.execute("UPDATE artifact_scripts SET revoked=1,revision=revision+1 WHERE artifact_id=? AND editor_actor=? AND revoked=0",(rid,actor))


def forget_participant(c,scope,actor):
    """Remove all alias control for a permanently removed participant in this workspace."""
    c.execute("UPDATE artifact_scripts SET editor_actor=NULL,revoked=1,"
              "revision=revision+CASE WHEN revoked=0 THEN 1 ELSE 0 END "
              "WHERE editor_actor=? AND artifact_id IN "
              "(SELECT id FROM shared_resources WHERE workspace=? AND kind='artifact')",(actor,scope))


def invalidate(c,rid):
    """An ownership transfer cannot reactivate a prior owner's script."""

    c.execute("UPDATE artifact_scripts SET revoked=1,revision=revision+1,editor_actor=NULL WHERE artifact_id=? AND revoked=0",(rid,))
    c.execute("UPDATE artifact_scripts SET editor_actor=NULL WHERE artifact_id=? AND editor_actor IS NOT NULL",(rid,))
    c.execute("UPDATE artifact_script_proposals SET status='invalidated',decided=CURRENT_TIMESTAMP WHERE artifact_id=? AND status='pending'",(rid,))



def proposal_entry(c,artifact_id,proposal_id):
    row=c.execute("SELECT * FROM artifact_script_proposals WHERE artifact_id=? AND proposal_id=?",(artifact_id,proposal_id)).fetchone()
    return dict(row) if row else None


def describe_proposal(row):
    """The immutable proposal includes its full source for informed review."""
    return {key:row[key] for key in ("proposal_id","artifact_id","alias","proposer","expected_revision","status","created","decided")} | json.loads(row["manifest"])


def _prune_proposals(c,artifact_id):
    # Keep pending proposals intact and a small bounded decision history; audit
    # events retain IDs and decisions separately.
    c.execute("""DELETE FROM artifact_script_proposals WHERE artifact_id=? AND status!='pending'
                 AND proposal_id NOT IN (SELECT proposal_id FROM artifact_script_proposals
                    WHERE artifact_id=? AND status!='pending' ORDER BY decided DESC,proposal_id DESC LIMIT ?)""",
              (artifact_id,artifact_id,MAX_PROPOSAL_HISTORY))


def propose_artifact_script(artifact_id: str, alias: str, libraries: list[Library], script: str,
                            data_fields: dict[str,str], asset_origins: list[str], expected_revision: int=0) -> dict:
    """Artifact editor/assigner: draft an immutable generic script manifest for owner/user review. A proposal is inert, never executes code, changes the active registration or grants access. Supply its current registration revision (zero for a new alias). The owner must approve the exact proposal; selected fields and binding consent are rechecked on approval."""
    with r.transaction(True) as c:
        scope,actor=r.principal(c)
        a=r.require(c,scope,artifact_id,actor,3,"artifact")
        if not a["owner"] or not r.owner_exists(c,scope,a["owner"]):
            raise ValueError("Artifact owner unavailable")
        manifest=normalize(alias,libraries,script,data_fields,asset_origins)
        old=entry(c,artifact_id,alias)
        if (old["revision"] if old else 0)!=expected_revision:
            raise ValueError("Script revision conflict; list scripts first")
        if not old and c.execute("SELECT count(*) FROM artifact_scripts WHERE artifact_id=?",(artifact_id,)).fetchone()[0]>=MAX_SCRIPTS:
            raise ValueError("Artifact script limit reached")
        pins=_pins(c,a,manifest)
        if c.execute("SELECT count(*) FROM artifact_script_proposals WHERE artifact_id=? AND status='pending'",(artifact_id,)).fetchone()[0]>=MAX_PENDING_PROPOSALS:
            raise ValueError("Pending script proposal limit reached; decide or discard earlier proposals")
        proposal_id=str(uuid.uuid4())
        c.execute("""INSERT INTO artifact_script_proposals(proposal_id,artifact_id,alias,artifact_owner,proposer,
                     expected_revision,manifest,binding_revisions,status) VALUES(?,?,?,?,?,?,?,?,'pending')""",
                  (proposal_id,artifact_id,alias,a["owner"],actor,expected_revision,
                   json.dumps(manifest,ensure_ascii=False,sort_keys=True),json.dumps(pins,sort_keys=True)))
        r.check_storage(c,scope)
        r.audit(c,a,actor,"script_proposed",{"proposal_id":proposal_id,"alias":alias,"expected_revision":expected_revision})
        return describe_proposal(proposal_entry(c,artifact_id,proposal_id))


def list_artifact_script_proposals(artifact_id: str) -> list[dict]:
    """Review pending and recently decided script proposals. The owner sees all; editors/assigners see only their own. Viewers cannot read an unapproved draft."""
    with r.transaction() as c:
        scope,actor=r.principal(c)
        a=r.require(c,scope,artifact_id,actor,3,"artifact")
        rows=c.execute("SELECT * FROM artifact_script_proposals WHERE artifact_id=? AND (? OR proposer=?) ORDER BY created DESC,proposal_id DESC",
                       (artifact_id,int(actor==a["owner"]),actor))
        return [describe_proposal(dict(row)) for row in rows]


def admin_list_proposals(scope,artifact_id):
    with r.transaction() as c:
        a=r.resource(c,scope,artifact_id)
        if a["kind"]!="artifact":
            raise ValueError("Not an artifact")
        return [describe_proposal(dict(row)) for row in c.execute(
            "SELECT * FROM artifact_script_proposals WHERE artifact_id=? ORDER BY created DESC,proposal_id DESC",(artifact_id,))]


def _decide(c,a,actor,proposal_id,approve,admin=False):
    row=proposal_entry(c,a["id"],proposal_id)
    if a["kind"]!="artifact" or not row or row["status"]!="pending":
        raise ValueError("Pending script proposal not found or accessible")
    if not admin and (actor!=a["owner"] if approve else actor not in (a["owner"],row["proposer"])):
        raise ValueError("Only the artifact owner can approve; the owner or proposer can reject")
    if approve:
        if not a["owner"] or a["owner"]!=row["artifact_owner"] or not r.owner_exists(c,a["workspace"],a["owner"]):
            raise ValueError("Artifact ownership changed; a new proposal is required")
        # An editor losing edit access invalidates the authorization to approve
        # their then-pending draft. The owner may register reviewed code directly.
        if not r.owner_exists(c,a["workspace"],row["proposer"]) or r.LEVEL[r.effective(c,a,row["proposer"])]<3:
            raise ValueError("Proposal author is no longer authorized; create a new proposal")
        manifest=json.loads(row["manifest"])
        # Exact approved source and audience semantics cannot silently change.
        if _pins(c,a,manifest)!=json.loads(row["binding_revisions"]):
            raise ValueError("Projection consent changed; create a new script proposal")
        result=_set(c,a,actor,row["alias"],manifest["libraries"],manifest["script"],
                    manifest["data_fields"],manifest["asset_origins"],row["expected_revision"],admin=admin)
    else:
        result=None
    status="approved" if approve else "rejected"
    c.execute("UPDATE artifact_script_proposals SET status=?,decided=CURRENT_TIMESTAMP WHERE proposal_id=?",
              (status,proposal_id))
    r.audit(c,a,actor,"script_proposal_"+status,{"proposal_id":proposal_id,"alias":row["alias"],
        **({"revision":result["revision"]} if result else {})},admin)
    decided=describe_proposal(proposal_entry(c,a["id"],proposal_id))
    _prune_proposals(c,a["id"])
    return {"proposal":decided,"registration":result}


def approve_artifact_script_proposal(artifact_id: str, proposal_id: str) -> dict:
    """Artifact owner only: approve an exact immutable pending proposal. Its active-registration revision, projected data consent and owner must still match. No source supplied by the approver is substituted."""
    with r.transaction(True) as c:
        scope,actor=r.principal(c)
        return _decide(c,r.require(c,scope,artifact_id,actor,4,"artifact"),actor,proposal_id,True)


def reject_artifact_script_proposal(artifact_id: str, proposal_id: str) -> dict:
    """Reject/discard an exact pending draft as artifact owner or its proposer. This never revokes or changes an active widget."""
    with r.transaction(True) as c:
        scope,actor=r.principal(c)
        return _decide(c,r.require(c,scope,artifact_id,actor,3,"artifact"),actor,proposal_id,False)


def admin_approve_proposal(scope,artifact_id,proposal_id):
    with r.transaction(True) as c:
        return _decide(c,r.resource(c,scope,artifact_id),scope,proposal_id,True,admin=True)


def admin_reject_proposal(scope,artifact_id,proposal_id):
    with r.transaction(True) as c:
        return _decide(c,r.resource(c,scope,artifact_id),scope,proposal_id,False,admin=True)
