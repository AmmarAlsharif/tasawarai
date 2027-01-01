from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations
from pydantic import BaseModel

from app.agents.context import current_connection
from app.agents.tooling import agent_tool
from app.models.brand import BrandListItem
from app.services import brands


class BrandList(BaseModel):
    brands: list[BrandListItem]


def register(server: MCPServer) -> None:
    @agent_tool(server, ToolAnnotations(read_only_hint=True))
    def list_brands() -> BrandList:
        """List the user's Brands, newest first, with each one's id and Brand Kit status."""
        return BrandList(brands=brands.list_brands(current_connection().user_id))
