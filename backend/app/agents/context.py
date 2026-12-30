"""Who is calling, for the length of one request to /mcp."""

from contextvars import ContextVar

from app.models.agent_connection import AgentConnection

_connection: ContextVar[AgentConnection] = ContextVar("agent_connection")

set_connection = _connection.set
reset_connection = _connection.reset


def current_connection() -> AgentConnection:
    """The Agent Connection behind the current tool call. Its ``user_id`` is the User's."""
    return _connection.get()
