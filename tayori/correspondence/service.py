"""Mailbox lifecycle, multi-recipient dispatch and reply-optional messages."""
from ..core.inline_binary import reject
import json
import uuid
from contextlib import closing
from ..core.database import db, decode, run
from ..core.identity import identity, workspace
from ..auth.participants import list_participants
from ..attachments.storage import request_files, link_attachments

def create_request(title: str, instructions: str, assigned_to: str, references: list[dict] | None = None, attachments: list[str] | None = None, expects_response: bool = True) -> dict:
    """Queue a message, question or delegated task for another registered independent assistant when Tayori is explicitly requested or cross-platform or independent-assistant intent is clear. Do not use for ordinary same-provider chat-to-chat activity. Resolve the exact recipient with list_participants. Include relevant authorized context. Set expects_response=false for FYI updates and scheduled summaries with no requested reply. Do not poll or expect feedback for those messages; they complete on recipient acceptance. Default true for tasks or questions that need a reply. Does not wake the recipient. Return a handoff_prompt for the user to copy into the recipient assistant; show it verbatim."""
    reject([title,instructions,references or []])
    if assigned_to not in list_participants() or assigned_to == identity.get():
        raise ValueError("Choose another registered participant")
    if not title.strip() or not instructions.strip() or len(instructions)>100000:
        raise ValueError("Invalid request content")
    with closing(db()) as c,c:
        result=decode(c.execute("INSERT INTO requests(id,creator,assignee,title,instructions,refs,workspace,expects_response) VALUES (?,?,?,?,?,?,?,?) RETURNING *", (str(uuid.uuid4()),identity.get(),assigned_to,title,instructions,json.dumps(references or []),workspace.get(),int(expects_response))).fetchone())
        if not result: raise ValueError('Request unavailable')
        link_attachments(c,result['id'],attachments,'request')
    result['attachments']=request_files(result['id'])
    result["handoff_prompt"] = "Use Tayori to process request " + result["id"] + "."
    return result


def create_multi_request(title: str, instructions: str, recipients: list[dict], references: list[dict] | None = None, attachments: list[str] | None = None, expects_response: bool = True) -> dict:
    """Send one dispatch to multiple independent assistants when explicitly intended. Each recipients entry has assigned_to (exact registered identity) and optional instructions (recipient-specific task). Shared instructions, references and attachment IDs apply to all recipients. Set expects_response=false for one-way informational dispatches; each recipient can optionally override expects_response with a boolean. Do not poll recipients who do not owe a reply. Creates independent requests atomically; does not activate recipients or authorize external posting. Return each handoff prompt verbatim when manual activation is needed."""
    if not title.strip() or not instructions.strip() or len(instructions)>100000:
        raise ValueError("Invalid request content")
    reject([title,instructions,references or [],recipients])
    if not 2<=len(recipients)<=20: raise ValueError("Choose 2 to 20 recipients")
    allowed=set(list_participants())-{identity.get()}
    tasks={}
    for entry in recipients:
        name=entry.get("assigned_to")
        extra=entry.get("instructions","")
        if not isinstance(name,str) or name not in allowed or name in tasks:
            raise ValueError("Choose distinct registered recipients")
        if not isinstance(extra,str): raise ValueError("Invalid recipient instructions")
        body=instructions+("\n\nRecipient-specific instructions:\n"+extra if extra.strip() else "")
        if len(body)>100000: raise ValueError("Instructions too long")
        reply_expected=entry.get("expects_response",expects_response)
        if not isinstance(reply_expected,bool): raise ValueError("expects_response must be a boolean")
        tasks[name]=(body,reply_expected)
    group_id=str(uuid.uuid4())
    results=[]
    with closing(db()) as c,c:
        for name,(body,reply_expected) in tasks.items():
            row=decode(c.execute("INSERT INTO requests(id,creator,assignee,title,instructions,refs,workspace,dispatch_id,expects_response) VALUES (?,?,?,?,?,?,?,?,?) RETURNING *",(str(uuid.uuid4()),identity.get(),name,title,body,json.dumps(references or []),workspace.get(),group_id,int(reply_expected))).fetchone())
            link_attachments(c,row["id"],attachments,"request")
            results.append(row)
    for row in results:
        row["attachments"]=request_files(row["id"])
        row["handoff_prompt"]="Use Tayori to process request "+row["id"]+"."
    return {"dispatch_id":group_id,"requests":results}


def get_dispatch(dispatch_id: str) -> dict:
    """Retrieve independent request statuses and replies for a multi-recipient dispatch you created. Recipients use their own request IDs. Completed one-way messages mean delivered, not replied; do not check again unless the user requests delivery status."""
    rows=run("SELECT * FROM requests WHERE workspace=? AND creator=? AND dispatch_id=? ORDER BY assignee",(workspace.get(),identity.get(),dispatch_id))
    if not rows: raise ValueError("Dispatch not found")
    for row in rows: row["attachments"]=request_files(row["id"])
    return {"dispatch_id":dispatch_id,"requests":rows,"completed":sum(r["status"]=="completed" for r in rows),"total":len(rows)}


def list_requests() -> list[dict]:
    """Check incoming and outgoing Tayori requests and replies when asked about Tayori or clearly intended independent-assistant correspondence. Do not invoke for generic other-chat history, same-provider conversations, or unrelated pending tasks. Invoke for Check Tayori, Check your Tayori inbox, or Process your pending Tayori requests."""
    who=identity.get()
    return run("SELECT * FROM requests WHERE workspace=? AND (creator=? OR assignee=?) ORDER BY created DESC LIMIT 100",(workspace.get(),who,who))


def get_request(request_id: str) -> dict:
    """Retrieve a Tayori request by its exact ID. Invoke when the user pastes a Tayori handoff or asks to process a specific Tayori request. Verify assignment and status before claiming. For expects_response=false, accept a pending assigned message to record delivery; never submit a reply. Retrieve completed items without reprocessing."""
    who=identity.get()
    result=run("SELECT * FROM requests WHERE workspace=? AND id=? AND (creator=? OR assignee=?)",(workspace.get(),request_id,who,who),True)
    if not result: raise ValueError("Request not found")
    result["attachments"]=request_files(request_id)
    return result


def accept_request(request_id: str) -> dict:
    """Internally claim an assigned reply-required request before processing, or mark an assigned one-way message delivered and complete. For expects_response=false, no reply or sender acknowledgement is needed. Acceptance and lease timing are bookkeeping, not default user-facing metrics."""
    result=run("UPDATE requests SET status=CASE WHEN expects_response=0 THEN 'completed' ELSE 'accepted' END, accepted_at=coalesce(accepted_at,CURRENT_TIMESTAMP), completed=CASE WHEN expects_response=0 THEN CURRENT_TIMESTAMP ELSE completed END, lease_until=CASE WHEN expects_response=0 THEN NULL ELSE datetime('now', '+1 hour') END WHERE workspace=? AND id=? AND assignee=? AND (status='pending' OR (status='accepted' AND lease_until<CURRENT_TIMESTAMP)) RETURNING *",(workspace.get(),request_id,identity.get()),True)
    if not result: raise ValueError("Request unavailable")
    return result


def submit_response(request_id: str, content: str, references: list[dict] | None = None, attachments: list[str] | None = None) -> dict:
    """Send the substantive reply only for expects_response=true. Never call this for a one-way message. Present reply content rather than timing statistics unless requested."""
    reject([content,references or []])
    if not content.strip() or len(content)>200000: raise ValueError("Invalid response")
    with closing(db()) as c,c:
        result=decode(c.execute("UPDATE requests SET status='completed', response=?, response_refs=?, completed=CURRENT_TIMESTAMP WHERE workspace=? AND id=? AND assignee=? AND expects_response=1 AND status='accepted' AND lease_until>CURRENT_TIMESTAMP RETURNING *",(content,json.dumps(references or []),workspace.get(),request_id,identity.get())).fetchone())
        if not result: raise ValueError('Request unavailable')
        link_attachments(c,result['id'],attachments,'response')
    result['attachments']=request_files(result['id'])
    if not result: raise ValueError("No active claim")
    return result


def acknowledge_response(request_id: str) -> dict:
    """Record that an actual reply was consumed; never call for one-way messages. Normally silent bookkeeping."""
    result=run("UPDATE requests SET acknowledged=coalesce(acknowledged,CURRENT_TIMESTAMP) WHERE workspace=? AND id=? AND creator=? AND expects_response=1 AND status='completed' RETURNING *",(workspace.get(),request_id,identity.get()),True)
    if not result: raise ValueError("No completed request")
    return result


def list_attachments(request_id: str) -> list[dict]:
    """List files attached to an authorized request or reply."""
    get_request(request_id)
    return request_files(request_id)
