"""Public raster previews for explicit, currently authorized artifact references."""
import hashlib
import threading
import time
from collections import OrderedDict
from html.parser import HTMLParser
from urllib.parse import urljoin

import anyio
import httpx

from ..attachments.hosted import check_url, private_download
from ..attachments.network import PinnedTransport, policy_mode

MAX_REFERENCES = 32
MAX_BYTES = 1024 * 1024
CACHE_BYTES = 16 * MAX_BYTES
CACHE_ENTRIES = 128
TTL = 300
FAIL_TTL = 30
MAX_INFLIGHT = 4


def public_mode():
    # Even a trusted private-file configuration cannot authorize public previews
    # to contact private infrastructure on behalf of a channel producer.
    return "strict" if policy_mode() == "strict" else "public"


def lookup(obj, path):
    for part in path.split("."):
        obj = obj.get(part) if isinstance(obj, dict) else None
    return obj


class References(HTMLParser):
    def __init__(self, values):
        super().__init__(convert_charrefs=True)
        self.values = values
        self.stack = []
        self.urls = {}

    def add(self, url):
        if len(self.urls) >= MAX_REFERENCES or not isinstance(url, str) or len(url) > 2048:
            return
        try:
            check_url(url, public_mode())
        except ValueError:
            return
        self.urls[url] = hashlib.sha256(url.encode()).hexdigest()

    def handle_starttag(self, tag, attrs):
        from .renderer import VOID
        attrs = dict(attrs)
        if tag == "img":
            field = attrs.get("data-tayori-thumbnail-field")
            if field:
                if field.startswith("item."):
                    repeat = next((p for _, p in reversed(self.stack) if p), None)
                    items = lookup(self.values, repeat) if repeat else None
                    if isinstance(items, list):
                        for item in items[:20]:
                            self.add(lookup({"item": item}, field))
                else:
                    self.add(lookup(self.values, field))
            else:
                self.add(attrs.get("data-tayori-thumbnail"))
        if tag not in VOID:
            self.stack.append((tag, attrs.get("data-tayori-repeat")))

    def handle_endtag(self, tag):
        if any(t == tag for t, _ in self.stack):
            while self.stack.pop()[0] != tag:
                pass


def manifest(source, projections):
    """Only references surviving the existing sanitizer and approved projections."""
    from .renderer import Template
    parser = Template()
    parser.feed(source or "")
    parser.close()
    body, _ = parser.result()
    refs = References({key: b["data"] for key, b in projections.items()
                       if b["status"] in ("ready", "empty")})
    refs.feed(body)
    refs.close()
    return refs.urls


def raster_type(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


async def fetch_preview(url):
    mode = public_mode()
    with private_download(), anyio.fail_after(12):
        for hop in range(4):
            host = check_url(url, mode)
            async with httpx.AsyncClient(timeout=6, follow_redirects=False,
                    trust_env=False, transport=PinnedTransport(host, mode)) as client:
                async with client.stream("GET", url, headers={"Accept": "image/png,image/jpeg,image/webp,image/gif", "Accept-Encoding": "identity"}) as response:
                    location = response.headers.get("location")
                    if response.status_code in (301, 302, 303, 307, 308) and mode != "strict" and location and hop < 3:
                        url = urljoin(url, location)
                        continue
                    if response.status_code != 200 or response.headers.get("content-encoding", "identity").lower() != "identity":
                        raise ValueError("Thumbnail unavailable")
                    mime = response.headers.get("content-type", "").split(";")[0].strip().lower()
                    if mime not in ("image/png", "image/jpeg", "image/gif", "image/webp"):
                        raise ValueError("Thumbnail is not a supported raster")
                    length = response.headers.get("content-length")
                    if length is not None and (not length.isdecimal() or int(length) > MAX_BYTES):
                        raise ValueError("Thumbnail too large")
                    data = bytearray()
                    async for chunk in response.aiter_raw(chunk_size=16384):
                        if len(data) + len(chunk) > MAX_BYTES:
                            raise ValueError("Thumbnail too large")
                        data.extend(chunk)
                    if raster_type(data) != mime:
                        raise ValueError("Invalid raster signature")
                    return bytes(data), mime
    raise ValueError("Thumbnail redirect limit")


# Process-local cache; no disk, database migration, image codec or runtime adapter.
# Access checks are performed by the route on every request, including cache hits.
_lock = threading.Lock()
_cache = OrderedDict()
_inflight = set()


async def preview(scope, artifact_id, url):
    key = (scope, artifact_id, public_mode(), url)
    now = time.monotonic()
    with _lock:
        for old in list(_cache):
            if _cache[old][0] <= now:
                del _cache[old]
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key][1]
        if key in _inflight or len(_inflight) >= MAX_INFLIGHT:
            return None
        _inflight.add(key)
    try:
        try:
            result = await fetch_preview(url)
        except (ValueError, httpx.HTTPError, httpx.InvalidURL, TimeoutError, OSError):
            result = None
        with _lock:
            _cache[key] = (time.monotonic() + (TTL if result else FAIL_TTL), result)
            while len(_cache) > CACHE_ENTRIES or sum(len(v[1][0]) for v in _cache.values() if v[1]) > CACHE_BYTES:
                _cache.popitem(last=False)
        return result
    finally:
        with _lock:
            _inflight.discard(key)
