"""Connecting an Agent, observed as the Agent, the web app or the User would."""

import logging
import threading
import time
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from jwt import PyJWKClientConnectionError

from app.config import Settings, settings
from app.core import auth
from app.main import app
from app.services import agent_connections
from app.services.agent_names import fallback_name
from tests.agent_client import CLAUDE_CODE, CODEX, AgentClient

METADATA_PATH = "/.well-known/oauth-protected-resource/mcp"
METADATA_URL = f"https://app.example.com{METADATA_PATH}"


@pytest.fixture
def agent_with(mcp_http, agent_token):
    """Return a function giving alice's Agent, with changes to its token."""

    def _agent_with(**token_changes) -> AgentClient:
        return AgentClient(mcp_http, agent_token("alice", **token_changes))

    return _agent_with


def test_an_agent_lists_only_the_signed_in_users_brands(sign_in, connect_agent):
    brand = sign_in("alice").post("/brands", json={"name": "Acme"}).json()
    sign_in("bob").post("/brands", json={"name": "Bobs Burgers"})

    listed = connect_agent("alice").call("list_brands")

    assert [(b["id"], b["name"], b["kit_status"]) for b in listed["brands"]] == [
        (brand["id"], "Acme", "not_started")
    ]


def test_an_agent_can_find_the_tools(connect_agent):
    agent = connect_agent("alice")

    started = agent.request(
        "initialize",
        {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"},
        },
    )
    tools = agent.request("tools/list").json()["result"]["tools"]

    assert started.json()["result"]["serverInfo"]["name"] == "Tasawar AI"
    list_brands = next(tool for tool in tools if tool["name"] == "list_brands")
    assert list_brands["annotations"]["readOnlyHint"] is True


# --- Turning the feature on ---


def test_agent_access_is_off_by_default():
    assert Settings(_env_file=None).MCP_ENABLED is False


def test_the_operator_can_change_the_agent_limits(monkeypatch):
    defaults = Settings(_env_file=None)
    monkeypatch.setenv("AGENT_MAX_UNFINISHED_GENERATIONS", "5")
    monkeypatch.setenv("AGENT_MAX_DAILY_GENERATIONS", "100")
    changed = Settings(_env_file=None)

    assert defaults.AGENT_MAX_UNFINISHED_GENERATIONS == 3
    assert defaults.AGENT_MAX_DAILY_GENERATIONS == 50
    assert changed.AGENT_MAX_UNFINISHED_GENERATIONS == 5
    assert changed.AGENT_MAX_DAILY_GENERATIONS == 100


@pytest.mark.parametrize("path", ["/mcp", METADATA_PATH, METADATA_PATH[:-4]])
def test_nothing_is_served_while_agent_access_is_off(monkeypatch, agent_token, path):
    monkeypatch.setattr(settings, "MCP_ENABLED", False)
    headers = {"Authorization": f"Bearer {agent_token('alice')}"}

    with TestClient(app) as http:
        assert http.get(path, headers=headers).status_code == 404
        assert http.post("/mcp", json={}, headers=headers).status_code == 404


@pytest.mark.parametrize(
    "address",
    [
        "",
        "app.example.com/mcp",
        "https://app.example.com",
        "https://app.example.com/mcp/",
        "https://app.example.com/api/mcp",
        "https://app.example.com/mcp?x=1",
    ],
)
def test_agent_access_cannot_be_turned_on_without_a_usable_address(address):
    with pytest.raises(ValueError, match="MCP_PUBLIC_URL"):
        Settings(_env_file=None, MCP_ENABLED=True, MCP_PUBLIC_URL=address)


@pytest.mark.parametrize(
    "address", ["https://app.example.com/mcp", "http://localhost:3001/mcp"]
)
def test_agent_access_can_be_turned_on_with_a_usable_address(address):
    enabled = Settings(_env_file=None, MCP_ENABLED=True, MCP_PUBLIC_URL=address)

    assert enabled.MCP_PUBLIC_URL == address


# --- Discovering sign-in ---


def test_an_agent_without_a_token_is_told_where_to_sign_in(mcp_http):
    response = AgentClient(mcp_http).request("tools/list")

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == (
        f'Bearer resource_metadata="{METADATA_URL}"'
    )


@pytest.mark.parametrize("path", [METADATA_PATH, METADATA_PATH[:-4]])
def test_the_sign_in_document_names_our_address_and_clerk(mcp_http, path):
    response = mcp_http.get(path)

    assert response.status_code == 200
    document = response.json()
    assert document["resource"] == "https://app.example.com/mcp"
    assert document["authorization_servers"] == ["https://clerk.example.com"]


# --- Which tokens are accepted ---


@pytest.mark.parametrize(
    "token_changes",
    [
        {"typ": "JWT"},
        {"iss": "https://clerk.other.com"},
        {"exp": int(time.time()) - 60},
        {"exp": None},
        {"aud": None},
        {"aud": "https://other.example.com/mcp"},
        {"aud": "https://app.example.com/mcp/"},
        {"sub": None},
        {"sub": " "},
        {"client_id": None},
        {"client_id": ""},
    ],
    ids=str,
)
def test_a_token_not_issued_to_an_agent_for_this_address_is_refused(
    agent_with, supabase, token_changes
):
    response = agent_with(**token_changes).request("tools/list")

    assert response.status_code == 401
    challenge = response.headers["www-authenticate"]
    assert 'error="invalid_token"' in challenge
    assert f'resource_metadata="{METADATA_URL}"' in challenge
    assert supabase.rows["agent_connections"] == []


def test_a_token_signed_by_someone_else_is_refused(mcp_http, agent_token):
    header, claims, _ = agent_token("alice").split(".")
    _, _, other_signature = agent_token("bob").split(".")
    forged = f"{header}.{claims}.{other_signature}"

    assert AgentClient(mcp_http, forged).request("tools/list").status_code == 401


def test_a_malformed_token_is_refused(mcp_http):
    assert AgentClient(mcp_http, "nonsense").request("tools/list").status_code == 401


def test_a_web_session_token_is_refused_at_mcp(mcp_http, web_token):
    response = AgentClient(mcp_http, web_token("alice")).request("tools/list")

    assert response.status_code == 401


@pytest.mark.parametrize("typ", ["at+jwt", "application/at+jwt", "AT+JWT"])
def test_an_agent_token_is_refused_by_the_web_api(client, supabase, agent_token, typ):
    # Even one carrying everything else the web app's own tokens have.
    token = agent_token(
        "alice", typ=typ, azp="http://localhost:3000", email="alice@example.com"
    )

    response = client.get("/brands", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_TOKEN"


def test_no_access_while_clerks_signing_keys_cannot_be_fetched(
    monkeypatch, connect_agent, supabase
):
    agent = connect_agent("alice")

    def fail(_token):
        raise PyJWKClientConnectionError("Clerk is down")

    monkeypatch.setattr(auth._jwks_client, "get_signing_key_from_jwt", fail)

    response = agent.request("tools/list")

    assert response.status_code == 503
    assert int(response.headers["retry-after"]) > 0
    assert supabase.rows["agent_connections"] == []


def test_no_access_while_the_agent_connection_cannot_be_checked(
    monkeypatch, connect_agent, supabase
):
    agent = connect_agent("alice")

    def fail(_name):
        raise ConnectionError("Supabase is down")

    monkeypatch.setattr(supabase, "table", fail)

    response = agent.request("tools/list")

    assert response.status_code == 503
    assert int(response.headers["retry-after"]) > 0


def test_a_page_on_another_site_cannot_call_mcp(connect_agent):
    agent = connect_agent("alice")

    def status(origin):
        return agent.request("tools/list", headers={"Origin": origin}).status_code

    assert status("https://evil.example.com") == 403
    assert status("https://app.example.com") == 200


# --- Agent Connections ---


def test_the_first_use_records_the_agent_connection(connect_agent, supabase):
    connect_agent("alice").call("list_brands")

    [connection] = supabase.rows["agent_connections"]
    [profile] = supabase.rows["profiles"]
    assert profile["clerk_user_id"] == "user_alice"
    assert connection["user_id"] == profile["user_id"]
    assert connection["client_id"] == CLAUDE_CODE
    assert connection["name"] == "Claude Code"
    assert connection["can_generate"] is False
    assert connection["disconnected_at"] is None


def test_later_uses_update_only_the_last_use(connect_agent, supabase):
    connect_agent("alice").call("list_brands")
    before = dict(supabase.rows["agent_connections"][0])

    connect_agent("alice").call("list_brands")

    [after] = supabase.rows["agent_connections"]
    assert datetime.fromisoformat(after.pop("last_used_at")) > datetime.fromisoformat(
        before.pop("last_used_at")
    )
    assert after == before


@pytest.fixture
def name_lookup(mcp_http, monkeypatch):
    """The lookup of an Agent's published name, which finds nothing at first."""

    class NameLookup:
        published = None
        lookups = 0
        may_answer = threading.Event()

        def __call__(self, client_id):
            self.lookups += 1
            self.may_answer.wait(5)
            return self.published or fallback_name(client_id)

    lookup = NameLookup()
    lookup.may_answer.set()
    monkeypatch.setattr(agent_connections, "fetch_agent_name", lookup)
    monkeypatch.setattr(agent_connections, "_name_retry_at", {})
    yield lookup
    lookup.may_answer.set()


def _wait_until(condition):
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.01)


def test_a_name_that_could_not_be_found_is_looked_up_again_later(
    monkeypatch, name_lookup, connect_agent, supabase
):
    monkeypatch.setattr(agent_connections, "_NAME_RETRY_SECONDS", 0)
    for user in ("alice", "bob"):
        connect_agent(user).call("list_brands")
    names = lambda: [c["name"] for c in supabase.rows["agent_connections"]]  # noqa: E731
    assert names() == ["claude.ai", "claude.ai"]
    name_lookup.published = "Claude Code"

    connect_agent("alice").call("list_brands")

    _wait_until(lambda: names() == ["Claude Code", "Claude Code"])


def test_a_missing_name_is_not_looked_up_on_every_use(name_lookup, connect_agent):
    for _ in range(5):
        connect_agent("alice").call("list_brands")

    time.sleep(0.1)
    assert name_lookup.lookups == 1


def test_looking_a_name_up_again_never_holds_up_the_agent(
    monkeypatch, name_lookup, connect_agent
):
    connect_agent("alice").call("list_brands")
    monkeypatch.setattr(agent_connections, "_NAME_RETRY_SECONDS", 0)
    monkeypatch.setattr(agent_connections, "_name_retry_at", {})
    name_lookup.may_answer.clear()

    connect_agent("alice").call("list_brands")

    _wait_until(lambda: name_lookup.lookups == 2)
    assert not name_lookup.may_answer.is_set()


def test_each_user_and_agent_has_its_own_connection(connect_agent, supabase):
    for user, client_id in [("alice", CLAUDE_CODE), ("alice", CODEX), ("bob", CODEX)]:
        connect_agent(user, client_id).call("list_brands")

    users = {p["user_id"]: p["clerk_user_id"] for p in supabase.rows["profiles"]}
    assert [
        (users[c["user_id"]], c["name"]) for c in supabase.rows["agent_connections"]
    ] == [
        ("user_alice", "Claude Code"),
        ("user_alice", "Codex"),
        ("user_bob", "Codex"),
    ]


def test_disconnecting_refuses_only_that_agent_from_its_next_request(
    connect_agent, supabase
):
    claude = connect_agent("alice")
    codex = connect_agent("alice", CODEX)
    bobs_claude = connect_agent("bob")
    for agent in (claude, codex, bobs_claude):
        agent.call("list_brands")
    connection = supabase.rows["agent_connections"][0]
    connection["disconnected_at"] = "2026-01-01T00:00:00+00:00"
    last_used_at = connection["last_used_at"]

    refused = claude.request("tools/list")

    assert refused.status_code == 403
    assert "https://app.example.com/account" in refused.json()["error_description"]
    assert connection["last_used_at"] == last_used_at
    codex.call("list_brands")
    bobs_claude.call("list_brands")


def test_a_disconnected_agent_stays_blocked_after_signing_in_again(
    connect_agent, supabase
):
    connect_agent("alice").call("list_brands")
    supabase.rows["agent_connections"][0]["disconnected_at"] = "2026-01-01T00:00:00Z"

    assert connect_agent("alice").request("tools/list").status_code == 403
    assert len(supabase.rows["agent_connections"]) == 1


# --- Keeping tokens out of records and logs ---


def test_tokens_never_reach_records_or_logs(
    monkeypatch, mcp_http, agent_token, supabase, caplog
):
    caplog.set_level(logging.DEBUG)
    good, expired = agent_token("alice"), agent_token("alice", exp=1)
    AgentClient(mcp_http, good).call("list_brands")
    AgentClient(mcp_http, expired).request("tools/list")

    def fail(*_args):
        raise RuntimeError("broken")

    monkeypatch.setattr(agent_connections, "record_use", fail)
    AgentClient(mcp_http, good).request("tools/list")

    written = caplog.text + str(supabase.rows)
    assert "broken" in written
    for token in (good, expired):
        for part in token.split("."):
            assert part not in written
