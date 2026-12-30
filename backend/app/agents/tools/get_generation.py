import base64
from typing import Annotated
from uuid import UUID

from mcp.server.mcpserver import MCPServer
from mcp_types import CallToolResult, ImageContent, TextContent, ToolAnnotations

from app.agents.context import current_connection
from app.agents.tooling import agent_tool
from app.models.generation import GenerationResponse, GenerationStatusEnum
from app.services import generations


def register(server: MCPServer) -> None:
    @agent_tool(server, ToolAnnotations(read_only_hint=True))
    def get_generation(
        brand_id: UUID, generation_id: UUID
    ) -> Annotated[CallToolResult, GenerationResponse]:
        """Get one Generation, finished or not.

        While status is pending or processing, check again every 10 seconds or so. Once
        it is succeeded, you also get a small preview to look at, and image_url is the
        public link to the full image. If it failed, error_message says why.
        """
        generation = generations.get_generation(
            brand_id, current_connection().user_id, generation_id
        )
        # Repeated as text, because some clients read nothing else.
        content = [TextContent(type="text", text=generation.model_dump_json())]
        if generation.status is GenerationStatusEnum.succeeded:
            preview = generations.load_preview(brand_id, generation_id)
            if preview is not None:
                content.append(
                    ImageContent(
                        type="image",
                        data=base64.b64encode(preview).decode(),
                        mime_type="image/jpeg",
                    )
                )
        return CallToolResult(
            content=content, structured_content=generation.model_dump(mode="json")
        )
