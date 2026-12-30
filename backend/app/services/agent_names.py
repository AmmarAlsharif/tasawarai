"""What to call an Agent, taken from the document its ``client_id`` points to.

Anyone may publish such a document, so both the address and the name are chosen by
someone we don't trust. The name is what the Agent calls itself, not proof of who it is.
"""

import asyncio
import ipaddress
import json
import logging
import socket
import threading
import time
import unicodedata
from concurrent.futures import Future
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import httpx

logger = logging.getLogger(__name__)

_MAX_NAME_LENGTH = 80
_MAX_DOCUMENT_BYTES = 16_384
_IPV6_INTERNET = ipaddress.ip_network("2000::/3")
_TIMEOUT = httpx.Timeout(3.0, connect=2.0)
# For the whole fetch, DNS included.
_DEADLINE_SECONDS = 5.0
# Fetches run on threads of their own. A DNS lookup can't be interrupted, so one may
# outlive its deadline, and it counts against this limit until it ends.
_MAX_FETCHES = 4
# Callers wait on the thread pool all requests share, so only a few may do so at once.
_MAX_WAITING = 8


class _UntrustedDocumentError(Exception):
    pass


class _TooBusyError(Exception):
    pass


@dataclass
class _Fetch:
    deadline: float
    document: Future[bytes] = field(default_factory=Future)


_fetches: dict[str, _Fetch] = {}
_fetches_lock = threading.Lock()
_waiting = threading.BoundedSemaphore(_MAX_WAITING)


def fetch_agent_name(client_id: str) -> str:
    """Return the Agent's published name, or its host's if that can't be had.

    Never raises: a missing name is no reason to refuse an Agent. Blocks for
    _DEADLINE_SECONDS at worst, so call it off the event loop. When too many fetches are
    under way it doesn't wait, and returns the host.
    """
    try:
        document = json.loads(_download(client_id))
        if document["client_id"] != client_id:
            raise _UntrustedDocumentError("it describes another client")
        name = _clean(document["client_name"])
        if name:
            return name
    except Exception as exc:
        logger.warning("No published name for agent %r: %r", client_id, exc)
    return _fallback_name(client_id)


def _download(client_id: str) -> bytes:
    """Return the document, sharing the fetch if one for this Agent is under way."""
    url = _checked_url(client_id)
    if not _waiting.acquire(blocking=False):
        raise _TooBusyError("too many callers are waiting")
    try:
        fetch = _join_or_start(client_id, url)
        return fetch.document.result(max(0.0, fetch.deadline - time.monotonic()))
    finally:
        _waiting.release()


def _checked_url(client_id: str) -> httpx.URL:
    url = urlsplit(client_id)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username
        or url.password
        or url.fragment
        or url.port not in (None, 443)
    ):
        raise _UntrustedDocumentError("not a plain https address")
    return httpx.URL(client_id)


def _join_or_start(client_id: str, url: httpx.URL) -> _Fetch:
    with _fetches_lock:
        fetch = _fetches.get(client_id)
        if fetch is None:
            if len(_fetches) >= _MAX_FETCHES:
                raise _TooBusyError("too many fetches are under way")
            fetch = _Fetch(deadline=time.monotonic() + _DEADLINE_SECONDS)
            # A daemon, so that a stuck DNS lookup can't delay shutdown.
            threading.Thread(
                target=_run, args=(client_id, url, fetch), name="agent-name", daemon=True
            ).start()
            _fetches[client_id] = fetch
        return fetch


def _run(client_id: str, url: httpx.URL, fetch: _Fetch) -> None:
    try:
        document = asyncio.run(_get(url, _public_ip(_ascii_host(url)), fetch.deadline))
    except BaseException as exc:
        fetch.document.set_exception(exc)
    else:
        fetch.document.set_result(document)
    finally:
        with _fetches_lock:
            del _fetches[client_id]


async def _get(url: httpx.URL, ip: str, deadline: float) -> bytes:
    # Async because it can be stopped at any point. httpx's own timeouts restart with
    # every byte, so a server that drips its answer would never reach them.
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    async with (
        asyncio.timeout(remaining),
        httpx.AsyncClient(
            timeout=_TIMEOUT, follow_redirects=False, trust_env=False
        ) as client,
        client.stream(
            "GET",
            # Connect to the very address that was checked. Looking the host up a second
            # time could give a private one.
            url.copy_with(host=ip),
            headers={
                "Host": _ascii_host(url),
                "Accept": "application/json",
                "Accept-Encoding": "identity",
            },
            # TLS still checks the certificate against the real host.
            extensions={"sni_hostname": _ascii_host(url)},
        ) as response,
    ):
        if response.status_code != 200:
            raise _UntrustedDocumentError(f"status {response.status_code}")
        body = b""
        async for chunk in response.aiter_raw():
            body += chunk
            if len(body) > _MAX_DOCUMENT_BYTES:
                raise _UntrustedDocumentError("too big")
        return body


def _ascii_host(url: httpx.URL) -> str:
    """The host as DNS, TLS and HTTP want it. url.host has non-ASCII names decoded."""
    return url.raw_host.decode("ascii")


def _public_ip(host: str) -> str:
    found = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    ips = [ipaddress.ip_address(entry[4][0]) for entry in found]
    if not ips or not all(_is_public(ip) for ip in ips):
        raise _UntrustedDocumentError("not on the public internet")
    # Prefer IPv4, which containers more often have a route for.
    return str(min(ips, key=lambda ip: ip.version))


def _is_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if not ip.is_global or ip.is_multicast:
        return False
    if ip.version == 4:
        return True
    # is_global alone lets through forms that wrap an IPv4 address, possibly a private
    # one, and the old site-local range. Of those, only 6to4 is inside 2000::/3.
    return ip in _IPV6_INTERNET and ip.sixtofour is None


def _clean(name: str) -> str:
    """Drop control and text-direction characters, and keep it to one short line."""
    visible = "".join(
        " " if char.isspace() else char
        for char in name
        if char.isspace() or not unicodedata.category(char).startswith("C")
    )
    return " ".join(visible.split())[:_MAX_NAME_LENGTH].strip()


def _fallback_name(client_id: str) -> str:
    try:
        host = urlsplit(client_id).hostname
    except ValueError:
        host = None
    return (host or "Unknown agent")[:_MAX_NAME_LENGTH]
