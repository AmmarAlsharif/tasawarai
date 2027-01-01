"""Agent Connections: which Agents may act for a User."""

import logging
import threading
import time
from datetime import datetime, timezone
from uuid import UUID

from app.core.supabase import get_service_client
from app.models.agent_connection import AgentConnection
from app.services.agent_names import fallback_name, fetch_agent_name
from app.services.errors import AgentConnectionNotFoundError, AgentDisconnectedError

logger = logging.getLogger(__name__)

_NAME_RETRY_SECONDS = 3600.0
# When this process may look up an Agent's name again, by client_id.
_name_retry_at: dict[str, float] = {}
_name_retry_lock = threading.Lock()


def record_use(user_id: str, client_id: str) -> AgentConnection:
    """Note that the Agent is acting for the User now, connecting it on first use.

    Raises AgentDisconnectedError if the User disconnected it.
    """
    connection = _touch(user_id, client_id)
    if connection is None and not _exists(user_id, client_id):
        _may_look_up_name(client_id)  # so that the next use doesn't try again at once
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
    if connection.name == fallback_name(client_id) and _may_look_up_name(client_id):
        _look_up_name_again(client_id)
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


def _may_look_up_name(client_id: str) -> bool:
    """Whether it is time for another try. If so, the next one has to wait again."""
    now = time.monotonic()
    with _name_retry_lock:
        if _name_retry_at.get(client_id, 0.0) > now:
            return False
        for expired in [c for c, retry_at in _name_retry_at.items() if retry_at <= now]:
            del _name_retry_at[expired]
        _name_retry_at[client_id] = now + _NAME_RETRY_SECONDS
        return True


def _look_up_name_again(client_id: str) -> None:
    """Replace the stand-in name of an Agent, without making its request wait."""

    def look_up() -> None:
        try:
            stand_in = fallback_name(client_id)
            name = fetch_agent_name(client_id)
            if name != stand_in:
                # For every User of this Agent: it publishes the same name to all.
                get_service_client().table("agent_connections").update(
                    {"name": name}
                ).eq("client_id", client_id).eq("name", stand_in).execute()
        except Exception:
            logger.exception("Could not update the name of agent %r", client_id)

    try:
        threading.Thread(target=look_up, name="agent-name-retry", daemon=True).start()
    except RuntimeError:  # no more threads can be started
        logger.exception("Could not look up the name of agent %r", client_id)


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
