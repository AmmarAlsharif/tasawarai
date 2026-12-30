"""Controlling Agents from the Account page, through the web API the page uses."""

import pytest

from app.config import settings
from tests.agent_client import CLAUDE_CODE, CODEX


def connections(web):
    response = web.get("/agent-connections")
    assert response.status_code == 200, response.text
    return {c["name"]: c for c in response.json()["connections"]}


def test_a_user_sees_the_address_and_no_agents_before_connecting_one(sign_in, mcp_http):
    response = sign_in("alice").get("/agent-connections")

    assert response.status_code == 200
    assert response.json() == {
        "mcp_url": "https://app.example.com/mcp",
        "connections": [],
    }


def test_a_user_sees_only_their_own_agents_last_used_first(sign_in, connect_agent):
    connect_agent("alice", CLAUDE_CODE).call("list_brands")
    connect_agent("alice", CODEX).call("list_brands")
    connect_agent("alice", CLAUDE_CODE).call("list_brands")
    connect_agent("bob", CODEX).call("list_brands")

    listed = sign_in("alice").get("/agent-connections").json()["connections"]

    assert [(c["name"], c["client_id"]) for c in listed] == [
        ("Claude Code", CLAUDE_CODE),
        ("Codex", CODEX),
    ]
    assert listed[0]["last_used_at"] > listed[1]["last_used_at"]
    assert all(c["disconnected_at"] is None for c in listed)


# --- Spending Permission ---


def allow_spending(web, connection_id, allowed=True):
    return web.patch(
        f"/agent-connections/{connection_id}", json={"can_generate": allowed}
    )


def test_generating_images_is_off_until_turned_on_for_that_agent(
    sign_in, connect_agent
):
    connect_agent("alice", CLAUDE_CODE).call("list_brands")
    connect_agent("alice", CODEX).call("list_brands")
    web = sign_in("alice")
    before = connections(web)
    codex_id = before["Codex"]["id"]

    turned_on = allow_spending(web, codex_id)
    while_on = connections(web)
    turned_off = allow_spending(web, codex_id, False)

    assert [c["can_generate"] for c in before.values()] == [False, False]
    assert turned_on.status_code == 200
    assert turned_on.json() == while_on["Codex"]
    assert while_on["Codex"]["can_generate"] is True
    assert while_on["Claude Code"]["can_generate"] is False
    assert turned_off.json()["can_generate"] is False
    assert connections(web)["Codex"]["can_generate"] is False


# --- Disconnecting and allowing again ---


def disconnect(web, connection_id):
    return web.post(f"/agent-connections/{connection_id}/disconnect")


def allow_again(web, connection_id):
    return web.post(f"/agent-connections/{connection_id}/allow-again")


def test_disconnecting_blocks_only_that_agent_from_its_next_request(
    sign_in, connect_agent
):
    claude = connect_agent("alice", CLAUDE_CODE)
    codex = connect_agent("alice", CODEX)
    bobs_claude = connect_agent("bob", CLAUDE_CODE)
    for agent in (claude, codex, bobs_claude):
        agent.call("list_brands")
    web = sign_in("alice")

    response = disconnect(web, connections(web)["Claude Code"]["id"])

    assert response.status_code == 200
    assert response.json()["disconnected_at"] is not None
    assert response.json() == connections(web)["Claude Code"]
    assert claude.request("tools/list").status_code == 403
    signed_in_again = connect_agent("alice", CLAUDE_CODE)
    assert signed_in_again.request("tools/list").status_code == 403
    codex.call("list_brands")
    bobs_claude.call("list_brands")


def test_allowing_an_agent_again_leaves_spending_off(sign_in, connect_agent):
    agent = connect_agent("alice")
    agent.call("list_brands")
    web = sign_in("alice")
    connection_id = connections(web)["Claude Code"]["id"]
    allow_spending(web, connection_id)
    disconnect(web, connection_id)

    response = allow_again(web, connection_id)

    assert response.status_code == 200
    assert response.json()["disconnected_at"] is None
    assert response.json()["can_generate"] is False
    agent.call("list_brands")
    assert connections(web)["Claude Code"]["can_generate"] is False


def test_a_disconnected_agent_cannot_be_given_spending(sign_in, connect_agent):
    connect_agent("alice").call("list_brands")
    web = sign_in("alice")
    connection_id = connections(web)["Claude Code"]["id"]
    disconnect(web, connection_id)

    response = allow_spending(web, connection_id)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "AGENT_DISCONNECTED"
    assert connections(web)["Claude Code"]["can_generate"] is False


# --- Who may use this ---


CHANGES = [
    ("PATCH", "", {"can_generate": True}),
    ("POST", "/disconnect", None),
    ("POST", "/allow-again", None),
]


@pytest.mark.parametrize("method, action, body", CHANGES)
def test_another_users_agent_looks_nonexistent(
    sign_in, connect_agent, method, action, body
):
    connect_agent("alice").call("list_brands")
    alice, bob = sign_in("alice"), sign_in("bob")
    before = connections(alice)

    def attempt(connection_id):
        path = f"/agent-connections/{connection_id}{action}"
        response = bob.request(method, path, json=body)
        return response.status_code, response.json()["error"]["code"]

    of_alice = attempt(before["Claude Code"]["id"])
    of_nobody = attempt("00000000-0000-4000-8000-000000000000")

    assert of_alice == of_nobody == (404, "AGENT_CONNECTION_NOT_FOUND")
    assert connections(alice) == before


@pytest.mark.parametrize("method, action, body", [("GET", None, None), *CHANGES])
def test_an_agent_cannot_see_or_change_agent_connections(
    sign_in, connect_agent, agent_token, mcp_http, method, action, body
):
    connect_agent("alice").call("list_brands")
    web = sign_in("alice")
    before = connections(web)
    path = "/agent-connections"
    if action is not None:
        path += f"/{before['Claude Code']['id']}{action}"

    response = mcp_http.request(
        method,
        path,
        json=body,
        headers={"Authorization": f"Bearer {agent_token('alice')}"},
    )

    assert response.status_code == 401
    assert connections(web) == before


@pytest.mark.parametrize("method, action, body", [("GET", None, None), *CHANGES])
def test_nothing_is_available_while_agent_access_is_off(
    sign_in, connect_agent, monkeypatch, supabase, method, action, body
):
    connect_agent("alice").call("list_brands")
    web = sign_in("alice")
    path = "/agent-connections"
    if action is not None:
        path += f"/{connections(web)['Claude Code']['id']}{action}"
    before = [dict(row) for row in supabase.rows["agent_connections"]]
    monkeypatch.setattr(settings, "MCP_ENABLED", False)

    response = web.request(method, path, json=body)

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "AGENT_ACCESS_OFF"
    assert supabase.rows["agent_connections"] == before
