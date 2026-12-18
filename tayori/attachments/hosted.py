"""Validate host-issued file URLs and report only sanitized diagnostic metadata."""
import logging
import os
import re
import socket
import ssl
from contextlib import contextmanager
from contextvars import ContextVar
from urllib.parse import urlsplit

import httpx
from .network import policy_mode

DEFAULT_DOMAINS = "oaiusercontent.com,openai.com"
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z", re.ASCII)
_PRIVATE_DOWNLOAD = ContextVar("private_hosted_file_download", default=False)


class _PrivateDownloadFilter(logging.Filter):
    def filter(self, record):
        # httpx's INFO message includes the complete request URL. Do not log
        # signed host URLs, even when the application's log level is INFO.
        return not _PRIVATE_DOWNLOAD.get()


logging.getLogger("httpx").addFilter(_PrivateDownloadFilter())


@contextmanager
def private_download():
    token = _PRIVATE_DOWNLOAD.set(True)
    try:
        yield
    finally:
        _PRIVATE_DOWNLOAD.reset(token)


def dns_name(host):
    """Return an ASCII DNS name suitable for diagnostics, never URL fragments."""
    if not host or len(host)>253 or not all(_LABEL.fullmatch(label) for label in host.split(".")):
        return None
    return host


def allowed_domains():
    return tuple(dict.fromkeys(
        domain for part in os.getenv("HOSTED_FILE_DOMAINS", DEFAULT_DOMAINS).split(",")
        if (domain := dns_name(part.strip().lower()))
    ))


def check_url(url,mode=None):
    """Validate before making any network request. Never echo raw URL input."""
    if not isinstance(url,str) or any(ord(c)<=32 or ord(c)==127 for c in url):
        raise ValueError("HOSTED_FILE_INVALID_URL: expected a valid HTTPS file URL without whitespace or control characters")
    try:
        parsed=urlsplit(url)
        host=dns_name(parsed.hostname)
        port=parsed.port
        userinfo=parsed.username is not None or parsed.password is not None
    except (ValueError,UnicodeError):
        raise ValueError("HOSTED_FILE_INVALID_URL: malformed hostname or port in file URL") from None
    if host is None:
        raise ValueError("HOSTED_FILE_INVALID_URL: missing or malformed DNS hostname")
    if parsed.scheme!="https":
        raise ValueError(f"HOSTED_FILE_INVALID_URL: hostname '{host}' must use HTTPS")
    if userinfo:
        raise ValueError(f"HOSTED_FILE_INVALID_URL: hostname '{host}' must not contain embedded credentials")
    if port not in (None,443):
        raise ValueError(f"HOSTED_FILE_INVALID_URL: hostname '{host}' must use HTTPS port 443")
    # Verify the HTTP client's interpretation matches the validated hostname.
    try:
        if httpx.URL(url).host!=host:
            raise ValueError("HOSTED_FILE_INVALID_URL: ambiguous file URL hostname")
    except (httpx.InvalidURL,UnicodeError):
        raise ValueError("HOSTED_FILE_INVALID_URL: file URL could not be parsed") from None
    mode=policy_mode() if mode is None else mode
    allowed=allowed_domains()
    if mode=="strict" and not any(host==d or host.endswith("."+d) for d in allowed):
        # Keep output bounded even if an administrator enters a very large list.
        summary=", ".join(allowed[:12]) or "(none configured)"
        if len(allowed)>12:
            summary+=f" (+{len(allowed)-12} more)"
        raise ValueError(
            f"HOSTED_FILE_DOMAIN_REJECTED: Hosted file URL is not on an allowed HTTPS domain; "
            f"rejected hostname '{host}'. Effective HOSTED_FILE_DOMAINS: {summary}. "
            "Ask the Tayori administrator to verify the trusted file-hosting domain."
        )
    return host


def _exception_chain(error):
    pending=[error]
    seen=set()
    while pending and len(seen)<16:
        current=pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        yield current
        pending.extend(x for x in (current.__cause__,current.__context__) if x is not None)


def transport_error(host,error):
    """Classify network failures without exposing exception strings or URLs."""
    chain=tuple(_exception_chain(error))
    # Some httpcore backends wrap getaddrinfo errors into ConnectError without
    # preserving the typed cause, so recognize common resolver phrases too.
    markers=("name or service not known","temporary failure in name resolution",
             "nodename nor servname provided","getaddrinfo failed","could not resolve host",
             "no address associated with hostname","name resolution failed","no such host is known","dns resolution failed")
    if any(isinstance(c,socket.gaierror) for c in chain) or (
        isinstance(error,httpx.ConnectError) and any(marker in str(c).lower() for c in chain for marker in markers)
    ):
        return f"HOSTED_FILE_DNS_FAILED: Tayori could not resolve hostname '{host}'"
    if isinstance(error,httpx.TimeoutException):
        return f"HOSTED_FILE_TIMEOUT: Tayori timed out downloading from hostname '{host}'"
    if any(isinstance(c,ssl.SSLError) for c in chain):
        return f"HOSTED_FILE_TLS_FAILED: Tayori could not establish a trusted HTTPS connection to hostname '{host}'"
    if isinstance(error,httpx.InvalidURL):
        return f"HOSTED_FILE_INVALID_URL: HTTP client rejected the file URL for hostname '{host}'"
    if isinstance(error,httpx.ConnectError):
        return f"HOSTED_FILE_CONNECTION_FAILED: Tayori could not connect to hostname '{host}'"
    return f"HOSTED_FILE_DOWNLOAD_FAILED: Tayori could not download from hostname '{host}'"


def status_error(host,status,location=None):
    if 300<=status<400:
        try:
            target=dns_name(urlsplit(location or "").hostname)
        except (ValueError,UnicodeError):
            target=None
        destination=f" to hostname '{target}'" if target else ""
        return f"HOSTED_FILE_REDIRECT_BLOCKED: hostname '{host}' returned HTTP {status}{destination}; redirect not permitted or limit reached"
    if status in (401,403,404,410):
        return (f"HOSTED_FILE_REFERENCE_UNAVAILABLE: hostname '{host}' returned HTTP {status}; "
                "file reference may have expired or access was denied; request a fresh reference")
    return f"HOSTED_FILE_HTTP_FAILED: hostname '{host}' returned HTTP {status}"
