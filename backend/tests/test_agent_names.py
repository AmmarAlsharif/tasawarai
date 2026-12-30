"""Looking up an Agent's name at an address the Agent's maker chose.

Anyone can publish such an address, so these cover what a hostile one can try. DNS and
the network are faked where they meet the standard library and httpx.
"""

import asyncio
import json
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from app.services import agent_names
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
        lookups = 0
        dns_answers = threading.Event()
        server_answers = True

        def publish(self, **document):
            self.response = httpx.Response(200, json={"client_id": ADDRESS} | document)

    fake = Web()
    fake.requests = []
    fake.dns_answers.set()

    def lookup(_host, port, **_kwargs):
        fake.lookups += 1
        fake.dns_answers.wait()
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port)) for ip in fake.ips
        ]

    async def send(_transport, request):
        fake.requests.append(request)
        if not fake.server_answers:
            await asyncio.sleep(60)
        # Unread, as it would arrive from the network.
        body = httpx.ByteStream(fake.response.content)
        return httpx.Response(
            fake.response.status_code, headers=fake.response.headers, stream=body
        )

    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    yield fake
    fake.dns_answers.set()


@pytest.fixture
def short_deadline(monkeypatch):
    monkeypatch.setattr(agent_names, "_DEADLINE_SECONDS", 0.3)


def fetch_together(addresses):
    """Fetch every name at once, as parallel first requests would."""
    with ThreadPoolExecutor(len(addresses)) as callers:
        return list(callers.map(fetch_agent_name, addresses))


def test_the_published_name_is_used(web):
    assert fetch_agent_name(ADDRESS) == "Ada"


def test_a_public_ipv6_address_is_contacted(web):
    web.ips = ["2606:2800:220:1::1"]

    assert fetch_agent_name(ADDRESS) == "Ada"


def test_it_connects_to_the_address_it_checked(web):
    fetch_agent_name(ADDRESS)

    [request] = web.requests
    assert request.url.host == PUBLIC_IP
    assert request.headers["host"] == "agent.example"
    assert request.extensions["sni_hostname"] == "agent.example"


def test_an_international_host_is_asked_for_in_its_ascii_form(web):
    address = "https://xn--mgbh0fb.example/client.json"
    web.publish(client_id=address, client_name="Ada")

    assert fetch_agent_name(address) == "Ada"
    assert web.requests[0].headers["host"] == "xn--mgbh0fb.example"


@pytest.mark.parametrize(
    "ips",
    [
        ["127.0.0.1"],
        ["10.0.0.5"],
        ["169.254.169.254"],
        ["::1"],
        ["::ffff:127.0.0.1"],
        ["224.0.0.1"],
        # IPv6 forms that lead to an IPv4 address, or to a site's own network.
        ["64:ff9b::a9fe:a9fe"],
        ["64:ff9b:1::a9fe:a9fe"],
        ["2002:7f00:1::"],
        ["2001:0:7f00:1::"],
        ["::127.0.0.1"],
        ["fec0::1"],
        ["fd00::1"],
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


def test_a_server_that_never_finishes_answering_is_given_up_on(web, short_deadline):
    web.server_answers = False
    started = time.monotonic()

    # More than may run at once, so each has to be really stopped, not left running.
    for number in range(10):
        address = f"https://slow{number}.example/client.json"
        assert fetch_agent_name(address) == f"slow{number}.example"

    assert time.monotonic() - started < 6
    assert len(web.requests) == 10
    web.server_answers = True
    assert fetch_agent_name(ADDRESS) == "Ada"


def test_slow_dns_holds_no_caller_and_does_not_pile_up(web, short_deadline):
    web.dns_answers.clear()
    addresses = [f"https://slow{number}.example/client.json" for number in range(30)]
    started = time.monotonic()

    names = fetch_together(addresses) + fetch_together(addresses)

    assert names == [f"slow{number}.example" for number in range(30)] * 2
    assert time.monotonic() - started < 3
    assert web.lookups <= 4

    web.dns_answers.set()
    give_up_at = time.monotonic() + 5
    while fetch_agent_name(ADDRESS) != "Ada":
        assert time.monotonic() < give_up_at, "fetching never recovered"
        time.sleep(0.01)
    # The lookups that came back too late were not followed by a request.
    assert {request.headers["host"] for request in web.requests} == {"agent.example"}


def test_parallel_first_requests_share_one_fetch(web):
    web.dns_answers.clear()
    threading.Timer(0.3, web.dns_answers.set).start()

    assert fetch_together([ADDRESS] * 5) == ["Ada"] * 5
    assert len(web.requests) == 1
