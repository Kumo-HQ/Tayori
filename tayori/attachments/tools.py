"""MCP file inputs and outputs; registration lives in mcp_api.server."""
import base64
import json
import os
from contextlib import closing
from urllib.parse import urlsplit
import httpx
from mcp.types import TextContent
from typing_extensions import TypedDict, NotRequired
from pydantic import ConfigDict
from ..core.config import MAX_ATTACHMENT_BYTES
from ..core.database import db
from .storage import attachment_access, attachment_meta, store_attachment
from .service import get_attachment_download_url

def upload_attachment(filename: str, mime_type: str, content_base64: str) -> dict:
    """LEGACY programmatic clients only. AI agents must not call this tool or generate, encode, read, print or pass Base64 file contents. Use upload_hosted_attachment, prepare_binary_upload with a raw binary file stream, or prepare_attachment_upload for manual upload instead. Existing non-model clients may still transmit pre-encoded bytes outside model context."""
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
    """Preferred native file upload for ChatGPT and compatible hosts. Pass the actual generated or uploaded file using the file input exposed by the host (file picker, reference, or absolute local path if requested by the tool). The host supplies download_url and file_id; do not fabricate either value. Try this first, even if you cannot directly inspect the raw bytes. Otherwise use prepare_binary_upload with a raw binary stream, or manual prepare_attachment_upload. Never use model-generated Base64. Returns an attachment ID to include in create_request or submit_response. If native file transfer is unavailable, use original bytes or manual upload."""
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


def get_attachment(attachment_id: str) -> list[TextContent]:
    """Return metadata and a short-lived original-file URL. Download the image directly into a vision tool. No encoded bytes are returned."""
    return [TextContent(type="text",text=json.dumps(get_attachment_download_url(attachment_id)))]


def read_attachment_chunk(attachment_id: str, offset: int=0, length: int=65536) -> dict:
    """Deprecated compatibility alias: returns a private binary download URL, never Base64. Download the entire file once; do not request further chunks."""
    if offset<0 or not 1<=length<=262144: raise ValueError("Invalid range")
    return {**get_attachment_download_url(attachment_id),"transfer":"binary_url","deprecated":True}
