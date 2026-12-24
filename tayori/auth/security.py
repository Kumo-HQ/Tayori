"""Shared token hashing and strict browser-origin checks."""
import hashlib
from urllib.parse import urlsplit
from fastapi import HTTPException

def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()

def browser_origin(public):
    """Serialize only the configured public origin, never request proxy headers."""
    url=urlsplit(public)
    if url.scheme not in ("http","https") or not url.hostname or url.username is not None or url.password is not None:
        raise ValueError("PUBLIC_URL must specify an HTTP(S) origin without credentials")
    host=url.hostname
    host="["+host+"]" if ":" in host else host.encode("idna").decode("ascii")
    port=url.port
    if port is not None and port!=(443 if url.scheme=="https" else 80):host+=":"+str(port)
    return url.scheme+"://"+host

def require_browser_origin(request, public):
    """Reject missing, opaque, duplicate and foreign origins; no Host fallback."""
    if request.headers.getlist("origin") != [browser_origin(public)]:
        raise HTTPException(403,"Invalid origin")
