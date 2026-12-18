"""MCP file inputs and outputs; registration lives in mcp_api.server."""
import base64
import json
from contextlib import closing
import httpx
from urllib.parse import urljoin
import anyio
from mcp.types import TextContent
from typing_extensions import TypedDict, NotRequired
from pydantic import ConfigDict
from ..core.config import MAX_ATTACHMENT_BYTES
from ..core.database import db
from .storage import attachment_access, attachment_meta, store_attachment
from .service import get_attachment_download_url
from .hosted import check_url, private_download, status_error, transport_error
from .network import policy_mode, PinnedTransport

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
    """Preferred native file upload for ChatGPT and compatible hosts. Pass the actual generated or uploaded file using the file input exposed by the host (file picker, reference, or absolute local path if requested by the tool). The host supplies download_url and file_id; do not fabricate either value. Try this first, even if you cannot directly inspect the raw bytes. Otherwise use prepare_binary_upload with a raw binary stream, or manual prepare_attachment_upload. Never use model-generated Base64. Returns an attachment ID to include in create_request or submit_response. If upload fails, report the sanitized error code and hostname to the user; never disclose the original signed URL or token. If native file transfer is unavailable, use original bytes or manual upload."""
    return await _fetch_file(file["download_url"],file.get("file_name") or "attachment",file.get("mime_type"))


async def import_external_file(url: str, filename: str, mime_type: str | None=None) -> dict:
    """Import an original file from a public HTTPS URL under the Tayori administrator's outbound policy. Use only with user's authorized external resources. Do not use signed URLs as persistent data or expose them in messages. Returns a private attachment ID; explicitly link approved images to artifacts using link_artifact_image. No Base64. Protected network addresses are blocked unless explicitly authorized by the server administrator."""
    return await _fetch_file(url,filename,mime_type)


async def _fetch_file(url,filename,mime_type):
    mode=policy_mode()
    data=bytearray()
    host=check_url(url,mode)
    try:
        # Bound total time over DNS, connections, streaming and redirect hops.
        with private_download(), anyio.fail_after(45):
            for hop in range(4):
                # A new client per hop prevents cookie, auth and referer carryover.
                async with httpx.AsyncClient(timeout=15,follow_redirects=False,trust_env=False,
                                             transport=PinnedTransport(host,mode)) as client:
                    async with client.stream("GET",url) as response:
                        location=response.headers.get("location")
                        if response.status_code in (301,302,303,307,308) and mode!="strict" and location and hop<3:
                            try: target=urljoin(url,location)
                            except (ValueError,UnicodeError):
                                raise ValueError("HOSTED_FILE_INVALID_URL: malformed redirect URL") from None
                            host=check_url(target,mode)
                            url=target
                            continue
                        if response.status_code!=200:
                            raise ValueError(status_error(host,response.status_code,location))
                        mime=mime_type or response.headers.get("content-type","application/octet-stream").split(";")[0].strip()
                        async for chunk in response.aiter_bytes():
                            if len(data)+len(chunk)>MAX_ATTACHMENT_BYTES: raise ValueError("Attachment too large")
                            data.extend(chunk)
                        return store_attachment(filename,mime,bytes(data))
    except (httpx.HTTPError,httpx.InvalidURL) as exc:
        raise ValueError(transport_error(host,exc)) from None
    except TimeoutError:
        raise ValueError(f"HOSTED_FILE_TIMEOUT: Tayori timed out downloading from hostname '{host}'") from None
    raise ValueError("HOSTED_FILE_REDIRECT_BLOCKED: too many redirects")


def get_attachment(attachment_id: str) -> list[TextContent]:
    """Return metadata and a short-lived original-file URL. Download the image directly into a vision tool. No encoded bytes are returned."""
    return [TextContent(type="text",text=json.dumps(get_attachment_download_url(attachment_id)))]


def read_attachment_chunk(attachment_id: str, offset: int=0, length: int=65536) -> dict:
    """Deprecated compatibility alias: returns a private binary download URL, never Base64. Download the entire file once; do not request further chunks."""
    if offset<0 or not 1<=length<=262144: raise ValueError("Invalid range")
    return {**get_attachment_download_url(attachment_id),"transfer":"binary_url","deprecated":True}
