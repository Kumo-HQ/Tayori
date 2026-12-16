"""Private URL issuance and manual-upload handoff, independent of transport."""
import hashlib
import os
import secrets
from contextlib import closing
from ..core.config import ATTACHMENT_DOWNLOAD_TTL
from ..core.database import db, run
from ..core.identity import identity, workspace
from .storage import attachment_access, attachment_meta

def get_attachment_download_url(attachment_id: str) -> dict:
    """Preferred attachment retrieval for image analysis and original files. Return a private URL valid for five minutes, scoped to one authorized attachment. Fetch it directly with an image/vision tool, browser, or runtime; do not read Base64 chunks. Anyone holding the URL can read this one file until expiration; keep it private. If the link expires, request another once when needed."""
    token = secrets.token_urlsafe(32)
    owner, who = workspace.get(), identity.get()
    with closing(db()) as c, c:
        c.execute("BEGIN IMMEDIATE")
        row = attachment_access(c, attachment_id)
        c.execute("DELETE FROM attachment_downloads WHERE expires<=unixepoch() OR NOT EXISTS (SELECT 1 FROM attachments WHERE id=attachment_downloads.attachment_id AND workspace=attachment_downloads.workspace)")
        c.execute("INSERT INTO attachment_downloads(token_hash,attachment_id,workspace,participant,expires) VALUES (?,?,?,?,unixepoch()+?)",
                  (hashlib.sha256(token.encode()).hexdigest(), attachment_id, owner, who, ATTACHMENT_DOWNLOAD_TTL))
    base = os.getenv("PUBLIC_URL", "http://localhost:8000").rstrip("/")
    return {**attachment_meta(row), "download_url": f"{base}/api/attachment-download/{attachment_id}?token={token}", "expires_in": ATTACHMENT_DOWNLOAD_TTL}


def prepare_attachment_upload() -> dict:
    """Create a private browser upload link for the current participant when original file bytes cannot be passed through MCP. Ask the user to upload the original file, then use the returned attachment ID. Link expires in 15 minutes and requires login to the same workspace."""
    if workspace.get()=="legacy": raise ValueError("Browser upload requires a browser workspace")
    token=secrets.token_urlsafe(32)
    run("INSERT INTO attachment_uploads(token,workspace,uploader,expires) VALUES (?,?,?,unixepoch()+900)",(hashlib.sha256(token.encode()).hexdigest(),workspace.get(),identity.get()))
    return {"upload_url":os.getenv("PUBLIC_URL","http://localhost:8000").rstrip("/")+"/dashboard/upload/"+token,"expires_in":900}
