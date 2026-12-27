"""User-confirmed, narrowly scoped choice submissions into independent channels."""
import hashlib
import json
import re
import uuid
from datetime import datetime, timezone

from ..core.inline_binary import reject
from ..resources import service as r, contracts
from .bindings import valid_name

MAX_ACTIONS=8
MAX_QUESTIONS=20
QUESTION_ID=re.compile(r"[A-Za-z0-9_.:-]{1,120}\Z")
RESPONSE_SCHEMA={
    "type":"object","additionalProperties":False,
    "required":["response_id","question_id","question_revision","question_channel_id","artifact_id","binding_alias","answer","respondent","submitted_at"],
    "properties":{
        "response_id":{"type":"string"},"question_id":{"type":"string"},
        "question_revision":{"type":"integer","minimum":1},"question_channel_id":{"type":"string"},
        "artifact_id":{"type":"string"},"binding_alias":{"type":"string"},
        "answer":{"type":"string"},"respondent":{"type":"string","const":"@user"},
        "submitted_at":{"type":"string"}
    }
}


def entry(c,artifact_id,alias):
    row=c.execute("SELECT * FROM artifact_actions WHERE artifact_id=? AND alias=?",(artifact_id,alias)).fetchone()
    if not row: raise ValueError("Action binding not found or not accessible")
    return dict(row)


def parties(c,scope,b):
    return tuple(r.resource(c,scope,b[k]) for k in ("artifact_id","input_channel_id","output_channel_id"))


def valid_parties(c,a,i,o):
    return (a["kind"]=="artifact" and i["kind"]=="channel" and o["kind"]=="channel"
            and o["mode"]=="collection" and i["id"]!=o["id"]
            and all(x["owner"] and r.owner_exists(c,a["workspace"],x["owner"]) for x in (a,i,o))
            and r.LEVEL[r.effective(c,i,a["owner"])]>=1 and r.LEVEL[r.effective(c,o,a["owner"])]>=1)


def available(c,a,i,o,b):
    return (not b["revoked"] and b["input_approved"] and b["output_approved"]
            and all(x["owner"]==b[k] for x,k in zip((a,i,o),("artifact_owner","input_owner","output_owner")))
            and valid_parties(c,a,i,o))


def describe(c,a,i,o,b):
    status="revoked" if b["revoked"] else "approved" if available(c,a,i,o,b) else "pending"
    return {**b,"status":status,"input_title":i["title"],"output_title":o["title"],"output_hub_id":o["hub_id"]}


def can_edit(c,resource,actor):
    return r.LEVEL[r.effective(c,resource,actor)]>=3


def delegated_editor(c,a,i,o,actor):
    # Sharing a dashboard alone does not grant authority over either channel.
    return can_edit(c,a,actor) and can_edit(c,i,actor) and can_edit(c,o,actor)


def can_consent(c,a,i,o,channel,actor):
    # A common owner has already entrusted the editor with all three resources.
    # Independently owned channels still require their own owner's consent.
    return actor==channel["owner"] or (channel["owner"]==a["owner"] and delegated_editor(c,a,i,o,actor))


def propose(c,scope,actor,a,i,alias,output_channel_id=None,output_hub_id=None,expected_revision=0,admin=False):
    if not valid_name(alias): raise ValueError("Invalid action alias")
    if a["kind"]!="artifact" or i["kind"]!="channel" or not a["owner"] or not i["owner"] or r.LEVEL[r.effective(c,i,a["owner"])]<1:
        raise ValueError("Artifact owner needs input channel read access")
    old=c.execute("SELECT * FROM artifact_actions WHERE artifact_id=? AND alias=?",(a["id"],alias)).fetchone()
    if (old["revision"] if old else 0)!=expected_revision: raise ValueError("Action binding revision conflict; list bindings first")
    if old and old["admin_managed"] and not admin: raise ValueError("Action binding controlled by the Tayori user")
    editor=not admin and actor!=a["owner"]
    if editor and old:
        _,previous_input,previous_output=parties(c,scope,old)
        if not delegated_editor(c,a,previous_input,previous_output,actor):
            raise ValueError("Only the owner may replace this action binding")
        if old["revoked"]:
            # Agent-managed revocations stop submission immediately, but a fully
            # delegated editor may explicitly re-propose the *same* common-owner
            # connection. Never recover a different owner's consent, a changed
            # destination, or a workspace-user-managed lock (checked above).
            common_owner = a["owner"]
            same_parties = common_owner and all(
                owner == common_owner for owner in (
                    previous_input["owner"], previous_output["owner"],
                    old["artifact_owner"], old["input_owner"], old["output_owner"]
                )
            )
            same_channels = (i["id"] == old["input_channel_id"]
                             and output_channel_id == old["output_channel_id"]
                             and output_hub_id is None)
            if not (same_parties and same_channels):
                raise ValueError("Only the owner may replace this revoked action binding")
    if editor and not can_edit(c,i,actor): raise ValueError("Editor needs edit access to the question channel")
    if not old and c.execute("SELECT count(*) FROM artifact_actions WHERE artifact_id=?",(a["id"],)).fetchone()[0]>=MAX_ACTIONS:
        raise ValueError("Action binding limit reached")
    if output_channel_id and output_hub_id: raise ValueError("Select an existing output channel OR a hub, not both")
    if output_channel_id:
        o=r.resource(c,scope,output_channel_id)
    else:
        if output_hub_id:
            hub=r.resource(c,scope,output_hub_id)
            if hub["kind"]!="hub" or (not admin and r.LEVEL[r.effective(c,hub,actor)]<3):
                raise ValueError("Output hub not editable")
        else:
            hub=r._create(c,scope,actor,"hub",f"{a['title'][:90]} · Responses",admin=admin,owner=a["owner"],response_artifact_id=a["id"] if editor else None)
        o=r.resource(c,scope,r._create(c,scope,actor,"channel",f"{alias} responses","collection",hub["id"],admin=admin,owner=a["owner"],schema=RESPONSE_SCHEMA,response_artifact_id=a["id"] if editor else None)["id"])
    if not valid_parties(c,a,i,o): raise ValueError("Use a distinct collection output channel readable by the artifact owner")
    if editor and not can_edit(c,o,actor): raise ValueError("Editor needs edit access to the response channel")
    c.execute("""INSERT INTO artifact_actions VALUES(?,?,?,?,?,?,?,?,?,?,0,?)
        ON CONFLICT(artifact_id,alias) DO UPDATE SET input_channel_id=excluded.input_channel_id,
        output_channel_id=excluded.output_channel_id,revision=excluded.revision,artifact_owner=excluded.artifact_owner,
        input_owner=excluded.input_owner,output_owner=excluded.output_owner,input_approved=excluded.input_approved,
        output_approved=excluded.output_approved,revoked=0,admin_managed=excluded.admin_managed""",
        (a["id"],alias,i["id"],o["id"],expected_revision+1,a["owner"],i["owner"],o["owner"],
         int(admin or can_consent(c,a,i,o,i,actor)),int(admin or can_consent(c,a,i,o,o,actor)),int(admin)))
    b=entry(c,a["id"],alias)
    r.audit(c,a,actor,"action_binding_proposed",{"alias":alias,"input_channel_id":i["id"],"output_channel_id":o["id"]},admin)
    return describe(c,a,i,o,b)


def bind_artifact_action(artifact_id: str, alias: str, input_channel_id: str,
                         output_channel_id: str | None=None, output_hub_id: str | None=None,
                         expected_revision: int=0) -> dict:
    """Artifact owner or authorized editor/assigner: connect a question channel to a distinct response collection. Input snapshot or collection records use question_id, question, options (2–8 distinct strings); collection source_key must equal question_id. Omit both output IDs to create a private response hub and collection automatically; provide output_hub_id to create a collection in an editable hub, or output_channel_id to select an existing readable collection. Editors must also have edit access to both channels. Consent is automatic for same-owner resources the editor can edit; separately owned channels still require their owners’ consent. An editor of all three same-owner resources may explicitly re-propose an agent-revoked binding using its exact revision and unchanged input/output IDs. Workspace-user-managed and separately owned revoked bindings remain owner-controlled. For per-item decisions, use a distinct <div data-tayori-action="ALIAS" data-tayori-question-id="QUESTION_ID"></div> for each stable question ID; omitting the selector renders all current questions. Returns output channel ID for list_channel_records. Submission only by authenticated browser user, never an agent."""
    with r.transaction(True) as c:
        scope,actor=r.principal(c)
        a=r.require(c,scope,artifact_id,actor,3,"artifact")
        i=r.require(c,scope,input_channel_id,actor,1,"channel")
        return propose(c,scope,actor,a,i,alias,output_channel_id,output_hub_id,expected_revision)


def list_artifact_actions(artifact_id: str | None=None, channel_id: str | None=None) -> list[dict]:
    """Artifact owner, editor/assigner with access to both channels, or input/output channel owner: inspect action binding consent and response destination. Provide artifact_id or channel_id."""
    if not artifact_id and not channel_id: raise ValueError("Provide artifact_id or channel_id")
    with r.transaction() as c:
        scope,actor=r.principal(c)
        artifact=r.require(c,scope,artifact_id,actor,3,"artifact") if artifact_id else None
        if channel_id: r.require(c,scope,channel_id,actor,4,"channel")
        result=[]
        for b in c.execute("""SELECT b.* FROM artifact_actions b JOIN shared_resources a ON a.id=b.artifact_id
           WHERE a.workspace=? AND (? IS NULL OR b.artifact_id=?) AND (? IS NULL OR b.input_channel_id=? OR b.output_channel_id=?) ORDER BY b.alias""",
           (scope,artifact_id,artifact_id,channel_id,channel_id,channel_id)):
            a,i,o=parties(c,scope,b)
            if artifact and actor!=a["owner"] and not channel_id and not all(r.LEVEL[r.effective(c,ch,actor)]>=1 for ch in (i,o)):
                continue
            result.append(describe(c,a,i,o,dict(b)))
        return result


def change(c,scope,actor,artifact_id,alias,expected_revision,action,admin=False):
    b=entry(c,artifact_id,alias)
    a,i,o=parties(c,scope,b)
    input_consent=can_consent(c,a,i,o,i,actor)
    output_consent=can_consent(c,a,i,o,o,actor)
    if not admin and not ((input_consent or output_consent) if action=="approve" else actor in (a["owner"],i["owner"],o["owner"])):
        raise ValueError("Action binding not accessible")
    if b["revision"]!=expected_revision: raise ValueError("Action binding revision conflict")
    if action=="approve":
        if b["revoked"] or (b["admin_managed"] and not admin) or not valid_parties(c,a,i,o) or any(x["owner"]!=b[k] for x,k in zip((a,i,o),("artifact_owner","input_owner","output_owner"))):
            raise ValueError("Action binding requires a new proposal")
        c.execute("""UPDATE artifact_actions SET input_approved=?,output_approved=?,revision=revision+1,admin_managed=?
           WHERE artifact_id=? AND alias=?""",(int(admin or input_consent or b["input_approved"]),
           int(admin or output_consent or b["output_approved"]),int(admin or b["admin_managed"]),artifact_id,alias))
    elif action=="revoke":
        c.execute("UPDATE artifact_actions SET revoked=1,revision=revision+1,admin_managed=? WHERE artifact_id=? AND alias=?",(int(admin or b["admin_managed"]),artifact_id,alias))
    elif action=="unlock" and admin and b["revoked"]:
        c.execute("UPDATE artifact_actions SET admin_managed=0,revision=revision+1 WHERE artifact_id=? AND alias=?",(artifact_id,alias))
    else: raise ValueError("Invalid action binding change")
    r.audit(c,a,actor,"action_binding_"+action,{"alias":alias},admin)
    return describe(c,a,i,o,entry(c,artifact_id,alias))


def approve_artifact_action(artifact_id: str, alias: str, expected_revision: int) -> dict:
    """Input/output channel owner, or editor of the artifact and both same-owner channels: approve exactly this action proposal. Independently owned channels still require owner consent. Grants no generic channel access."""
    with r.transaction(True) as c:
        scope,actor=r.principal(c)
        return change(c,scope,actor,artifact_id,alias,expected_revision,"approve")


def revoke_artifact_action(artifact_id: str, alias: str, expected_revision: int) -> dict:
    """Artifact, input or output owner: stop future submissions immediately. Existing response records remain."""
    with r.transaction(True) as c:
        scope,actor=r.principal(c)
        return change(c,scope,actor,artifact_id,alias,expected_revision,"revoke")


def invalidate(c,rid,target=None):
    if target is None:
        c.execute("UPDATE artifact_actions SET revoked=1,revision=revision+1 WHERE revoked=0 AND (artifact_id=? OR input_channel_id=? OR output_channel_id=?)",(rid,rid,rid))
    else:
        c.execute("UPDATE artifact_actions SET revoked=1,revision=revision+1 WHERE revoked=0 AND artifact_owner=? AND (input_channel_id=? OR output_channel_id=?)",(target,rid,rid))


def question(value):
    if not isinstance(value,dict): return None
    qid=value.get("question_id");label=value.get("question");options=value.get("options")
    if not isinstance(qid,str) or not QUESTION_ID.fullmatch(qid) or not isinstance(label,str) or not 1<=len(label)<=1000:
        return None
    if not isinstance(options,list) or not 2<=len(options)<=8 or any(not isinstance(x,str) or not 1<=len(x)<=120 for x in options) or len(set(options))!=len(options):
        return None
    try: reject({"question_id":qid,"question":label,"options":options})
    except ValueError: return None
    return {"question_id":qid,"question":label,"options":options}


def questions(c,i):
    if i["mode"]=="snapshot":
        rows=c.execute("SELECT value,version,NULL AS source_key FROM shared_versions WHERE resource_id=? AND version=?",(i["id"],i["version"]))
    else:
        rows=c.execute("SELECT value,version,source_key FROM shared_records WHERE resource_id=? ORDER BY version DESC LIMIT ?",(i["id"],MAX_QUESTIONS))
    result=[]
    for row in rows:
        q=question(json.loads(row["value"]))
        if not q: continue
        if i["mode"]=="collection":
            if row["source_key"]!=q["question_id"]: continue
            # Ambiguous IDs across producers must never be answered.
            if c.execute("SELECT count(*) FROM shared_records WHERE resource_id=? AND json_extract(value,'$.question_id')=?",(i["id"],q["question_id"])).fetchone()[0]!=1: continue
        result.append(q|{"question_revision":row["version"]})
    return result


def record_key(b,q):
    # One response per question revision for this artifact/action. Binding changes
    # cannot rewrite an existing response in the same destination.
    raw=json.dumps([b["artifact_id"],b["alias"],b["input_channel_id"],q["question_id"],q["question_revision"]],separators=(",",":"))
    return "response-"+hashlib.sha256(raw.encode()).hexdigest()


def existing(c,b,q):
    row=c.execute("SELECT value FROM shared_records WHERE resource_id=? AND producer=? AND source_key=?",(b["output_channel_id"],r.USER_OWNER,record_key(b,q))).fetchone()
    return json.loads(row["value"]) if row else None


def data(c,a):
    result={}
    for b in c.execute("SELECT * FROM artifact_actions WHERE artifact_id=? ORDER BY alias",(a["id"],)):
        a,i,o=parties(c,a["workspace"],b)
        if not available(c,a,i,o,b):
            result[b["alias"]]={"status":"unavailable"}
            continue
        items=[]
        for q in questions(c,i):
            prior=existing(c,b,q)
            items.append(q|{"answered":prior["answer"] if prior else None})
        result[b["alias"]]={"status":"ready","revision":b["revision"],"destination":o["title"],"questions":items}
    return result


def submit(scope,artifact_id,alias,action_revision,artifact_revision,question_id,question_revision,answer):
    """Session-authenticated user submissions only; called by the browser route."""
    with r.transaction(True) as c:
        b=entry(c,artifact_id,alias)
        a,i,o=parties(c,scope,b)
        if not available(c,a,i,o,b): raise ValueError("Action binding unavailable")
        if b["revision"]!=action_revision or a["version"]!=artifact_revision: raise ValueError("Action changed; reload before answering")
        q=next((q for q in questions(c,i) if q["question_id"]==question_id and q["question_revision"]==question_revision),None)
        if not q or not isinstance(answer,str) or answer not in q["options"]: raise ValueError("Question changed or answer is not allowed")
        old=existing(c,b,q)
        if old:
            if old["answer"]!=answer: raise ValueError("Question already answered")
            return {"response_id":old["response_id"],"replayed":True}
        value={"response_id":str(uuid.uuid4()),"question_id":question_id,"question_revision":question_revision,
               "question_channel_id":i["id"],"artifact_id":artifact_id,"binding_alias":alias,"answer":answer,
               "respondent":r.USER_OWNER,"submitted_at":datetime.now(timezone.utc).isoformat()}
        contracts.validate(contracts.validator(contracts.current(c,o["id"])["schema"]),value)
        raw=r.encode(value)
        c.execute("INSERT OR IGNORE INTO shared_producer_ids VALUES (?,?,?)",(scope,r.USER_OWNER,str(uuid.uuid4())))
        producer=c.execute("SELECT id FROM shared_producer_ids WHERE workspace=? AND participant=?",(scope,r.USER_OWNER)).fetchone()[0]
        v=o["version"]+1
        c.execute("INSERT INTO shared_records VALUES (?,?,?,?,?,?)",(o["id"],producer,r.USER_OWNER,record_key(b,q),raw,v))
        stats=c.execute("SELECT count(*),coalesce(sum(length(CAST(value AS BLOB))),0) FROM shared_records WHERE resource_id=?",(o["id"],)).fetchone()
        if stats[0]>r.MAX_RECORDS or stats[1]>10*1024*1024: raise ValueError("Collection storage limit reached")
        c.execute("UPDATE shared_resources SET version=? WHERE id=?",(v,o["id"]))
        r.check_storage(c,scope)
        r.audit(c,o,scope,"action_response_saved",{"artifact_id":artifact_id,"question_id":question_id,"response_id":value["response_id"]},True)
        return {"response_id":value["response_id"],"replayed":False}


def admin_list(scope,artifact_id):
    with r.transaction() as c:
        a=r.resource(c,scope,artifact_id)
        return [describe(c,*parties(c,scope,b),dict(b)) for b in c.execute("SELECT * FROM artifact_actions WHERE artifact_id=? ORDER BY alias",(a["id"],))]
