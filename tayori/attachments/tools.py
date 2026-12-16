"""MCP file inputs and outputs; registration lives in mcp_api.server."""
import base64
import json
import os
from contextlib import closing
from urllib.parse import urlsplit
import httpx
from mcp.types import ImageContent, TextContent
from typing_extensions import TypedDict, NotRequired
from pydantic import ConfigDict
from ..core.config import MAX_ATTACHMENT_BYTES, INLINE_IMAGE_TYPES
from ..core.database import db
from .storage import attachment_access, attachment_meta, store_attachment
from .service import get_attachment_download_url

def upload_attachment(filename: str, mime_type: str, content_base64: str) -> dict:
    """Upload original authorized file bytes as base64. If a file runtime is available, encode the actual file there, not by guessing tokens. If unavailable, use prepare_attachment_upload for a manual browser upload. Never substitute a description or regenerate an original. Use returned ID in create_request or submit_response."""
    if len(content_base64)>4*((MAX_ATTACHMENT_BYTES+2)//3): raise ValueError("Attachment too large")
    data=base64.b64decode(content_base64,validate=True)
    return store_attachment(filename,mime_type,data)


class HostedFile(TypedDict):
    # Match the documented OpenAI file object, including strict property names.
    __pydantic_config__ = ConfigDict(extra="forbid")
    download_url: str
    file_id: str
    mime_type: NotRequired[str]
    file_name: NotRequired[str]


async def upload_hosted_attachment(file: HostedFile) -> dict:
    """Preferred native file upload for ChatGPT and compatible hosts. Pass the actual generated or uploaded file using the file input exposed by the host (file picker, reference, or absolute local path if requested by the tool). The host supplies download_url and file_id; do not fabricate either value. Try this before falling back to base64 or manual upload, even if you cannot directly inspect the raw bytes. Returns an attachment ID to include in create_request or submit_response. If native file transfer is unavailable, use original bytes or manual upload."""
    url=file["download_url"]
    parsed=urlsplit(url)
    host=parsed.hostname or ""
    allowed=tuple(x.strip().lower() for x in os.getenv("HOSTED_FILE_DOMAINS","oaiusercontent.com,openai.com").split(",") if x.strip())
    if parsed.scheme!="https" or parsed.username or parsed.password or parsed.port not in (None,443) or not any(host==d or host.endswith("."+d) for d in allowed):
        raise ValueError("Hosted file URL is not on an allowed HTTPS domain")
    data=bytearray()
    try:
        async with httpx.AsyncClient(timeout=30,follow_redirects=False,trust_env=False) as client:
            async with client.stream("GET",url) as response:
                if response.status_code!=200: raise ValueError("Hosted file download failed or expired; request a fresh file reference")
                mime=file.get("mime_type") or response.headers.get("content-type","application/octet-stream").split(";")[0].strip()
                async for chunk in response.aiter_bytes():
                    if len(data)+len(chunk)>MAX_ATTACHMENT_BYTES: raise ValueError("Attachment too large")
                    data.extend(chunk)
    except httpx.HTTPError:
        raise ValueError("Hosted file download failed; request a fresh file reference") from None
    return store_attachment(file.get("file_name") or "attachment",mime,bytes(data))


def get_attachment(attachment_id: str) -> list[TextContent | ImageContent]:
    """Retrieve native MCP image content for supported images up to 2 MiB, only if the host can render it as vision input. For general file access, larger images, or hosts that expose image data as text, use get_attachment_download_url and fetch the original once. Do not read Base64 chunks for visual analysis."""
    with closing(db()) as c:
        row=attachment_access(c,attachment_id)
        if row["mime_type"] in INLINE_IMAGE_TYPES and row["size"]<=2097152:
            return [TextContent(type="text",text=json.dumps(attachment_meta(row))), ImageContent(type="image",data=base64.b64encode(row["data"]).decode(),mimeType=row["mime_type"])]
    # Hosts that ask for native content for unsupported/large files get a direct
    # download URL rather than being directed to read raw Base64 text.
    return [TextContent(type="text",text=json.dumps(get_attachment_download_url(attachment_id)))]


def read_attachment_chunk(attachment_id: str, offset: int=0, length: int=65536) -> dict:
    """Last-resort exact-byte recovery only when no native or binary HTTP download is possible and a local runtime can decode bytes outside the model context. Never use for image description or visual analysis; prefer get_attachment_download_url or native get_attachment. Decode separately, concatenate, verify SHA256."""
    if offset<0 or not 1<=length<=262144: raise ValueError("Invalid range")
    with closing(db()) as c:
        row=attachment_access(c,attachment_id)
        if offset>row["size"]: raise ValueError("Invalid offset")
        data=row["data"][offset:offset+length]
        return {**attachment_meta(row),"offset":offset,"next_offset":offset+len(data),"eof":offset+len(data)>=row["size"],"content_base64":base64.b64encode(data).decode()}
