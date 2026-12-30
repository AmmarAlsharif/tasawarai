"""Agent Connections: which Agents may act for a User."""

from datetime import datetime, timezone
from uuid import UUID

from app.core.supabase import get_service_client
from app.models.agent_connection import AgentConnection
from app.services.agent_names import fetch_agent_name
from app.services.errors import AgentConnectionNotFoundError, AgentDisconnectedError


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


def list_connections(user_id: str) -> list[AgentConnection]:
    """Return all the User's Agent Connections, disconnected ones included."""
    result = (
        get_service_client()
        .table("agent_connections")
        .select("*")
        .eq("user_id", user_id)
        .order("last_used_at", desc=True)
        .execute()
    )
    return [AgentConnection(**row) for row in result.data]


def set_spending_permission(
    connection_id: UUID, user_id: str, allowed: bool
) -> AgentConnection:
    """Raises AgentDisconnectedError if the User disconnected the Agent."""
    # Checked in the update itself, so a disconnect at the same moment always wins.
    connection = _update_owned(
        connection_id, user_id, {"can_generate": allowed}, only_if_connected=True
    )
    if connection is None:
        if any(c.id == str(connection_id) for c in list_connections(user_id)):
            raise AgentDisconnectedError
        raise AgentConnectionNotFoundError
    return connection


def disconnect(connection_id: UUID, user_id: str) -> AgentConnection:
    """Block the Agent from its next request on, and take back Spending Permission."""
    now = datetime.now(timezone.utc).isoformat()
    connection = _update_owned(
        connection_id, user_id, {"disconnected_at": now, "can_generate": False}
    )
    if connection is None:
        raise AgentConnectionNotFoundError
    return connection


def allow_again(connection_id: UUID, user_id: str) -> AgentConnection:
    """Lift a disconnect. Spending Permission stays off, as disconnecting left it."""
    connection = _update_owned(connection_id, user_id, {"disconnected_at": None})
    if connection is None:
        raise AgentConnectionNotFoundError
    return connection


def _update_owned(
    connection_id: UUID, user_id: str, values: dict, only_if_connected: bool = False
) -> AgentConnection | None:
    """Update the User's own connection and return it, or None if nothing matched."""
    query = (
        get_service_client()
        .table("agent_connections")
        .update(values)
        .eq("id", str(connection_id))
        .eq("user_id", user_id)
    )
    if only_if_connected:
        query = query.is_("disconnected_at", "null")
    result = query.execute()
    return AgentConnection(**result.data[0]) if result.data else None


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
