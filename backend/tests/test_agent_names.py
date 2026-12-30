"""Looking up an Agent's name at an address the Agent's maker chose.

Anyone can publish such an address, so these cover what a hostile one can try. DNS and
the network are faked where they meet the standard library and httpx.
"""

import json
import socket

import httpx
import pytest

from app.services.agent_names import fetch_agent_name

ADDRESS = "https://agent.example/client.json"
PUBLIC_IP = "93.184.216.34"


@pytest.fixture
def web(monkeypatch):
    """The outside world: what DNS says, what the server answers, and what was asked."""

    class Web:
        ips = [PUBLIC_IP]
        response = httpx.Response(200, json={"client_id": ADDRESS, "client_name": "Ada"})
        requests = []

        def publish(self, **document):
            self.response = httpx.Response(200, json={"client_id": ADDRESS, **document})

    fake = Web()
    fake.requests = []

    def lookup(_host, port, **_kwargs):
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port)) for ip in fake.ips
        ]

    def send(_transport, request):
        fake.requests.append(request)
        # Unread, as it would arrive from the network.
        body = httpx.ByteStream(fake.response.content)
        return httpx.Response(
            fake.response.status_code, headers=fake.response.headers, stream=body
        )

    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", send)
    return fake


def test_the_published_name_is_used(web):
    assert fetch_agent_name(ADDRESS) == "Ada"


def test_it_connects_to_the_address_it_checked(web):
    fetch_agent_name(ADDRESS)

    [request] = web.requests
    assert request.url.host == PUBLIC_IP
    assert request.headers["host"] == "agent.example"
    assert request.extensions["sni_hostname"] == "agent.example"


@pytest.mark.parametrize(
    "ips",
    [
        ["127.0.0.1"],
        ["10.0.0.5"],
        ["169.254.169.254"],
        ["::1"],
        ["::ffff:127.0.0.1"],
        ["224.0.0.1"],
        [PUBLIC_IP, "192.168.1.1"],
        [],
    ],
    ids=str,
)
def test_a_private_network_is_never_contacted(web, ips):
    web.ips = ips

    assert fetch_agent_name(ADDRESS) == "agent.example"
    assert web.requests == []


@pytest.mark.parametrize(
    "client_id, name",
    [
        ("http://agent.example/client.json", "agent.example"),
        ("https://agent.example:8443/client.json", "agent.example"),
        ("https://user:pw@agent.example/client.json", "agent.example"),
        ("https://agent.example/client.json#x", "agent.example"),
        ("https://[", "Unknown agent"),
        ("dcr_abc123", "Unknown agent"),
    ],
)
def test_an_unusual_address_is_never_contacted(web, client_id, name):
    assert fetch_agent_name(client_id) == name
    assert web.requests == []


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(404),
        httpx.Response(302, headers={"Location": "http://127.0.0.1/"}),
        httpx.Response(200, text="not json"),
        httpx.Response(200, json=["Ada"]),
        httpx.Response(200, json={"client_id": "https://x.example", "client_name": "Ada"}),
        httpx.Response(200, json={"client_id": ADDRESS}),
        httpx.Response(200, json={"client_id": ADDRESS, "client_name": " \u202e "}),
        httpx.Response(
            200,
            text=json.dumps({"client_id": ADDRESS, "client_name": "Ada"}) + " " * 20_000,
        ),
    ],
    ids=[
        "missing",
        "redirect",
        "not json",
        "not an object",
        "someone else's",
        "unnamed",
        "blank",
        "too big",
    ],
)
def test_a_document_that_cannot_be_trusted_falls_back_to_the_host(web, response):
    web.response = response

    assert fetch_agent_name(ADDRESS) == "agent.example"
    assert len(web.requests) == 1


def test_a_name_cannot_disguise_or_flood_the_page_it_is_shown_on(web):
    web.publish(client_name="  Cl\u202eau\x00de\n\n Code  " + "x" * 200)

    name = fetch_agent_name(ADDRESS)

    assert name.startswith("Claude Code xxx")
    assert len(name) == 80
