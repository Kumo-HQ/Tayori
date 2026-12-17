"""One-time, metadata-bound upload capabilities for runtimes without MCP credentials."""
import hashlib
import os
import re
import secrets
from contextlib import closing

from fastapi import HTTPException, Request

from ..core.config import ATTACHMENT_UPLOAD_TTL, MAX_WORKSPACE_ATTACHMENT_BYTES
from ..core.database import db
from ..core.identity import identity, participants, workspace
from .storage import store_attachment_in_transaction, validate_attachment_metadata


def _active(c, owner, who):
    if owner == "legacy":
        return who in participants
    return c.execute("""SELECT 1 FROM participants p WHERE owner=? AND name=? AND
        (token_hash IS NOT NULL OR EXISTS (SELECT 1 FROM oauth_tokens t
            WHERE t.owner=p.owner AND t.participant=p.name AND t.expires>unixepoch()))""",
        (owner, who)).fetchone() is not None


def prepare_binary_upload(filename: str, mime_type: str, size: int) -> dict:
    """Get a private single-use five-minute URL to POST the original file bytes from a runtime, without an OAuth token. Provide actual filename, MIME and byte size (stat the file). Use the returned method and headers with a binary file stream (curl --data-binary @file, Python file opened rb, etc.); do not encode, print or generate Base64. Only metadata is returned after transfer; use its id as the attachment ID. Keep the URL private. If native hosted or runtime transfer is unavailable, offer manual prepare_attachment_upload."""
    validate_attachment_metadata(filename, mime_type, size)
    owner, who = workspace.get(), identity.get()
    token = secrets.token_urlsafe(32)
    with closing(db()) as c, c:
        c.execute("BEGIN IMMEDIATE")
        if not _active(c, owner, who):
            raise ValueError("Participant is not authorized")
        c.execute("DELETE FROM binary_upload_grants WHERE expires<=unixepoch()")
        pending = c.execute("SELECT count(*) FROM binary_upload_grants WHERE workspace=? AND participant=?", (owner, who)).fetchone()[0]
        if pending >= 50:
            raise ValueError("Too many outstanding upload grants; use existing grants or wait for expiration")
        used = c.execute("SELECT coalesce(sum(size),0) FROM attachments WHERE workspace=?", (owner,)).fetchone()[0]
        if used + size > MAX_WORKSPACE_ATTACHMENT_BYTES:
            raise ValueError("Workspace quota exceeded")
        c.execute("""INSERT INTO binary_upload_grants
            (token_hash,workspace,participant,filename,mime_type,size,expires)
            VALUES (?,?,?,?,?,?,unixepoch()+?)""",
            (hashlib.sha256(token.encode()).hexdigest(), owner, who, filename, mime_type.lower(), size, ATTACHMENT_UPLOAD_TTL))
    base = os.getenv("PUBLIC_URL", "http://localhost:8000").rstrip("/")
    return {"upload_url": f"{base}/api/attachment-upload/{token}", "method": "POST",
            "headers": {"Content-Type": mime_type.lower()}, "size": size,
            "expires_in": ATTACHMENT_UPLOAD_TTL, "single_use": True}


def _grant(c, key):
    row = c.execute("SELECT * FROM binary_upload_grants WHERE token_hash=? AND expires>unixepoch()", (key,)).fetchone()
    if not row or not _active(c, row["workspace"], row["participant"]):
        raise HTTPException(404, "Upload grant expired or unavailable")
    return row


async def redeem_binary_upload(request: Request, token: str):
    """Accept only original raw bytes; consume grant atomically with successful storage."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        raise HTTPException(404, "Upload grant expired or unavailable")
    key = hashlib.sha256(token.encode()).hexdigest()
    with closing(db()) as c:
        grant = _grant(c, key)
    if request.headers.get("content-type", "").lower() != grant["mime_type"]:
        raise HTTPException(415, "Use the granted Content-Type")
    if request.headers.get("content-encoding", "identity").lower() != "identity":
        raise HTTPException(415, "Send original unencoded bytes")
    declared = request.headers.get("content-length")
    if declared is not None and declared != str(grant["size"]):
        raise HTTPException(400, "Upload size differs from grant")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > grant["size"]:
            raise HTTPException(413, "Upload exceeds granted size")
        data.extend(chunk)
    if len(data) != grant["size"]:
        raise HTTPException(400, "Upload size differs from grant")
    try:
        with closing(db()) as c, c:
            c.execute("BEGIN IMMEDIATE")
            # Recheck expiry, authorization and replay after reading the body.
            row = _grant(c, key)
            result = store_attachment_in_transaction(c, row["filename"], row["mime_type"], bytes(data),
                                                     row["workspace"], row["participant"])
            c.execute("DELETE FROM binary_upload_grants WHERE token_hash=?", (key,))
            return result
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
