from uuid import UUID

from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations
from pydantic import BaseModel

from app.agents.context import current_connection
from app.agents.tooling import agent_tool
from app.models.generation import GenerationListItem
from app.services import generations


class GenerationPage(BaseModel):
    generations: list[GenerationListItem]
    next_cursor: str | None


def register(server: MCPServer) -> None:
    @agent_tool(server, ToolAnnotations(read_only_hint=True))
    def list_generations(brand_id: UUID, cursor: str | None = None) -> GenerationPage:
        """List a Brand's Generations, newest first, whether made here or in the web app.

        Includes unfinished and failed ones, so this finds a Generation whose id you
        lost. Prompts are shortened; get_generation has the full one. For the next page,
        pass next_cursor as cursor; it is null on the last page. Before trying a failed
        one again, check it with get_generation: the user may have been charged.
        """
        page, next_cursor = generations.list_all_generations(
            brand_id, current_connection().user_id, cursor
        )
        return GenerationPage(generations=page, next_cursor=next_cursor)
