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
