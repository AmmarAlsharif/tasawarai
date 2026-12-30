"""The Account page's control of Agents. Only the User can use it, never an Agent."""

from uuid import UUID

from fastapi import APIRouter, Depends

from app.config import settings
from app.core.auth import User, get_current_user
from app.models.agent_connection import (
    AgentConnectionResponse,
    AgentConnectionsResponse,
    UpdateAgentConnectionRequest,
)
from app.services import agent_connections
from app.services.errors import AgentAccessOffError


def _require_agent_access() -> None:
    if not settings.MCP_ENABLED:
        raise AgentAccessOffError


router = APIRouter(
    prefix="/agent-connections",
    tags=["agent-connections"],
    dependencies=[Depends(_require_agent_access)],
)


@router.get("", response_model=AgentConnectionsResponse)
def list_agent_connections(current_user: User = Depends(get_current_user)):
    return {
        "mcp_url": settings.MCP_PUBLIC_URL,
        "connections": agent_connections.list_connections(current_user.id),
    }


@router.patch("/{connection_id}", response_model=AgentConnectionResponse)
def update_agent_connection(
    connection_id: UUID,
    body: UpdateAgentConnectionRequest,
    current_user: User = Depends(get_current_user),
):
    return agent_connections.set_spending_permission(
        connection_id, current_user.id, body.can_generate
    )


@router.post("/{connection_id}/disconnect", response_model=AgentConnectionResponse)
def disconnect_agent(
    connection_id: UUID, current_user: User = Depends(get_current_user)
):
    return agent_connections.disconnect(connection_id, current_user.id)


@router.post("/{connection_id}/allow-again", response_model=AgentConnectionResponse)
def allow_agent_again(
    connection_id: UUID, current_user: User = Depends(get_current_user)
):
    return agent_connections.allow_again(connection_id, current_user.id)
