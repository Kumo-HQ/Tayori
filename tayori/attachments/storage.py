"""Existing SQLite binary storage, authorization and correspondence attachment links."""
import hashlib
import re
import uuid
from contextlib import closing
from ..core.database import db
from ..core.identity import identity, workspace
from ..core.config import MAX_ATTACHMENT_BYTES, MAX_WORKSPACE_ATTACHMENT_BYTES

def attachment_meta(row):
    return {k:row[k] for k in ("id","filename","mime_type","size","sha256")}


def attachment_access(c, aid, owner=None, who=None):
    owner=workspace.get() if owner is None else owner
    who=identity.get() if who is None else who
    row=c.execute("""SELECT a.* FROM attachments a WHERE a.id=? AND a.workspace=? AND
      (a.uploader=? OR EXISTS(SELECT 1 FROM request_attachments l JOIN requests r ON r.id=l.request_id
      WHERE l.attachment_id=a.id AND r.workspace=a.workspace AND (r.creator=? OR r.assignee=?))
      OR EXISTS(SELECT 1 FROM artifact_images i JOIN shared_resources s ON s.id=i.artifact_id
        WHERE i.attachment_id=a.id AND s.workspace=a.workspace AND s.kind='artifact'
        AND (s.owner=? OR EXISTS(SELECT 1 FROM shared_grants g WHERE g.resource_id=s.id AND g.participant=? AND g.role IN ('viewer','contributor','editor','assigner')))))""",
      (aid,owner,who,who,who,who,who)).fetchone()
    if not row: raise ValueError("Attachment not found")
    return row


def validate_attachment_metadata(filename, mime_type, size):
    if not filename or len(filename)>200 or any(ord(x)<32 or x in "/\\" for x in filename) or filename in (".",".."):
        raise ValueError("Invalid filename")
    if not re.fullmatch(r"[A-Za-z0-9!#$&^_.+-]+/[A-Za-z0-9!#$&^_.+-]+",mime_type) or len(mime_type)>120:
        raise ValueError("Invalid MIME type")
    if not 1<=size<=MAX_ATTACHMENT_BYTES: raise ValueError("Invalid attachment size")


def store_attachment_in_transaction(c, filename, mime_type, data, owner, who):
    """Store using the caller's write transaction, including quota validation."""
    validate_attachment_metadata(filename,mime_type,len(data))
    used=c.execute("SELECT coalesce(sum(size),0) FROM attachments WHERE workspace=?",(owner,)).fetchone()[0]
    if used+len(data)>MAX_WORKSPACE_ATTACHMENT_BYTES: raise ValueError("Workspace quota exceeded")
    aid=str(uuid.uuid4())
    c.execute("INSERT INTO attachments(id,workspace,uploader,filename,mime_type,size,sha256,data) VALUES (?,?,?,?,?,?,?,?)",
              (aid,owner,who,filename,mime_type.lower(),len(data),hashlib.sha256(data).hexdigest(),data))
    return attachment_meta(c.execute("SELECT * FROM attachments WHERE id=?",(aid,)).fetchone())


def store_attachment(filename,mime_type,data):
    with closing(db()) as c,c:
        c.execute("BEGIN IMMEDIATE")
        return store_attachment_in_transaction(c,filename,mime_type,data,workspace.get(),identity.get())


def request_files(request_id):
    with closing(db()) as c:
        return [{**attachment_meta(r),"direction":r["direction"]} for r in c.execute("SELECT a.id,a.filename,a.mime_type,a.size,a.sha256,l.direction FROM attachments a JOIN request_attachments l ON a.id=l.attachment_id WHERE l.request_id=? AND a.workspace=?",(request_id,workspace.get()))]


def link_attachments(c, request_id, ids, direction):
    if len(ids or [])>20: raise ValueError("Too many attachments")
    for aid in dict.fromkeys(ids or []):
        attachment_access(c,aid)
        c.execute("INSERT INTO request_attachments VALUES (?,?,?)",(request_id,aid,direction))


def delete_unattached_file(attachment_id: str) -> dict:
    """Delete your own unlinked upload."""
    with closing(db()) as c,c:
        n=c.execute("DELETE FROM attachments WHERE id=? AND workspace=? AND uploader=? AND NOT EXISTS(SELECT 1 FROM request_attachments WHERE attachment_id=attachments.id) AND NOT EXISTS(SELECT 1 FROM artifact_images WHERE attachment_id=attachments.id)",(attachment_id,workspace.get(),identity.get())).rowcount
        if not n: raise ValueError("File unavailable or attached")
    return {"deleted":True}
