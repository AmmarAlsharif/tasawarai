"""What to call an Agent, taken from the document its ``client_id`` points to.

Anyone may publish such a document, so both the address and the name are chosen by
someone we don't trust. The name is what the Agent calls itself, not proof of who it is.
"""

import ipaddress
import json
import logging
import socket
import time
import unicodedata
from urllib.parse import urlsplit

import httpx

logger = logging.getLogger(__name__)

_MAX_NAME_LENGTH = 80
_MAX_DOCUMENT_BYTES = 16_384
_TIMEOUT = httpx.Timeout(3.0, connect=2.0)
_DEADLINE_SECONDS = 5.0


class _UntrustedDocumentError(Exception):
    pass


def fetch_agent_name(client_id: str) -> str:
    """Return the Agent's published name, or its host's if that can't be had.

    Never raises: a missing name is no reason to refuse an Agent. Blocks for several
    seconds at worst, so call it off the event loop.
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

    # Connect to the very address that was checked. Looking the host up a second time
    # could give a private one.
    address = httpx.URL(client_id).copy_with(host=_public_ip(url.hostname))
    deadline = time.monotonic() + _DEADLINE_SECONDS
    with (
        httpx.Client(timeout=_TIMEOUT, follow_redirects=False, trust_env=False) as client,
        client.stream(
            "GET",
            address,
            headers={
                "Host": url.hostname,
                "Accept": "application/json",
                "Accept-Encoding": "identity",
            },
            # TLS still checks the certificate against the real host.
            extensions={"sni_hostname": url.hostname},
        ) as response,
    ):
        if response.status_code != 200:
            raise _UntrustedDocumentError(f"status {response.status_code}")
        body = b""
        for chunk in response.iter_raw():
            body += chunk
            if len(body) > _MAX_DOCUMENT_BYTES or time.monotonic() > deadline:
                raise _UntrustedDocumentError("too big or too slow")
        return body


def _public_ip(host: str) -> str:
    found = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    ips = [ipaddress.ip_address(entry[4][0]) for entry in found]
    if not ips or not all(ip.is_global and not ip.is_multicast for ip in ips):
        raise _UntrustedDocumentError("not on the public internet")
    # Prefer IPv4, which containers more often have a route for.
    return str(min(ips, key=lambda ip: ip.version))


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
