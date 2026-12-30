from datetime import datetime
from typing import Optional

from pydantic import BaseModel


class AgentConnection(BaseModel):
    id: str
    user_id: str
    client_id: str
    name: str
    # The Spending Permission.
    can_generate: bool
    disconnected_at: Optional[datetime] = None
    first_used_at: datetime
    last_used_at: datetime


class AgentConnectionResponse(BaseModel):
    id: str
    client_id: str
    name: str
    can_generate: bool
    disconnected_at: Optional[datetime]
    first_used_at: datetime
    last_used_at: datetime


class UpdateAgentConnectionRequest(BaseModel):
    can_generate: bool


class AgentConnectionsResponse(BaseModel):
    # The address the User adds to an Agent to connect it.
    mcp_url: str
    connections: list[AgentConnectionResponse]
