"""Authenticated binary upload and private, expiring binary downloads."""
import hashlib
import logging
import re
from contextlib import closing
from urllib.parse import quote
from fastapi import HTTPException, Request
from fastapi.responses import Response
from ..core.config import INLINE_IMAGE_TYPES, MAX_ATTACHMENT_BYTES
from ..core.database import db
from ..core.identity import participants
from .storage import attachment_access, store_attachment

# Do not include bearer download URLs in Uvicorn access logs.
# Reverse proxies should likewise omit the query string for this endpoint.
class RedactAttachmentDownload(logging.Filter):
    def filter(self, record):
        return not any(path in record.getMessage() for path in ("/api/attachment-download/", "/api/attachment-upload/"))


def attachment_download(attachment_id: str, token: str = ""):
    headers = {
        "Cache-Control": "private, no-store, max-age=0",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; sandbox",
    }
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        return Response(status_code=404, headers=headers)
    with closing(db()) as c:
        grant = c.execute("SELECT workspace,participant FROM attachment_downloads WHERE token_hash=? AND attachment_id=? AND expires>unixepoch()",
                          (hashlib.sha256(token.encode()).hexdigest(), attachment_id)).fetchone()
        if not grant:
            return Response(status_code=404, headers=headers)
        owner, who = grant["workspace"], grant["participant"]
        if owner == "legacy":
            active = who in participants
        else:
            active = c.execute("SELECT 1 FROM participants WHERE owner=? AND name=?", (owner, who)).fetchone()
        if not active:
            return Response(status_code=404, headers=headers)
        try:
            row = attachment_access(c, attachment_id, owner=owner, who=who)
        except ValueError:
            return Response(status_code=404, headers=headers)
    inline = row["mime_type"] in INLINE_IMAGE_TYPES
    headers["Content-Disposition"] = ("inline" if inline else "attachment") + "; filename*=UTF-8''" + quote(row["filename"], safe="")
    headers["Content-Length"] = str(row["size"])
    return Response(row["data"], media_type=row["mime_type"] if inline else "application/octet-stream", headers=headers)


async def binary_upload(request:Request, filename:str):
    """Authenticated raw binary upload; Content-Type is the file MIME type."""
    data=bytearray()
    async for chunk in request.stream():
        if len(data)+len(chunk)>MAX_ATTACHMENT_BYTES: raise HTTPException(413,"Attachment too large")
        data.extend(chunk)
    try: return store_attachment(filename,request.headers.get("content-type","application/octet-stream"),bytes(data))
    except ValueError as exc: raise HTTPException(400,str(exc))
