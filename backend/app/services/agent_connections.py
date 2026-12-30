"""Agent Connections: which Agents may act for a User."""

from datetime import datetime, timezone

from app.core.supabase import get_service_client
from app.models.agent_connection import AgentConnection
from app.services.agent_names import fetch_agent_name


class AgentDisconnectedError(Exception):
    """The User disconnected this Agent, and only they can allow it again."""


def record_use(user_id: str, client_id: str) -> AgentConnection:
    """Note that the Agent is acting for the User now, connecting it on first use.

    Raises AgentDisconnectedError if the User disconnected it.
    """
    connection = _touch(user_id, client_id)
    if connection is None and not _exists(user_id, client_id):
        get_service_client().table("agent_connections").upsert(
            {
                "user_id": user_id,
                "client_id": client_id,
                "name": fetch_agent_name(client_id),
            },
            on_conflict="user_id,client_id",
            ignore_duplicates=True,
        ).execute()
        connection = _touch(user_id, client_id)
    if connection is None:
        raise AgentDisconnectedError
    return connection


def _touch(user_id: str, client_id: str) -> AgentConnection | None:
    """Update the last use and return the connection, unless missing or disconnected."""
    result = (
        get_service_client()
        .table("agent_connections")
        .update({"last_used_at": datetime.now(timezone.utc).isoformat()})
        .eq("user_id", user_id)
        .eq("client_id", client_id)
        .is_("disconnected_at", "null")
        .execute()
    )
    return AgentConnection(**result.data[0]) if result.data else None


def _exists(user_id: str, client_id: str) -> bool:
    result = (
        get_service_client()
        .table("agent_connections")
        .select("id")
        .eq("user_id", user_id)
        .eq("client_id", client_id)
        .execute()
    )
    return bool(result.data)
