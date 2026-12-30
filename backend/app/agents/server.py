"""The MCP server at /mcp, inside the backend process."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from app.agents.gate import AgentGate
from app.agents.links import public_origin
from app.agents.tooling import AgentServer
from app.agents.tools import register_tools
from app.config import settings

_INSTRUCTIONS = (
    "Tasawar AI makes on-brand social media images. Everything belongs to a Brand, "
    "so start with list_brands and pass the Brand's id to the other tools. When a "
    "tool reports an error, its fix_url is the page where the user can sort it out."
)


class _McpEndpoint:
    """Hands requests to the current session manager, which works for one lifespan only."""

    manager: StreamableHTTPSessionManager

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self.manager.handle_request(scope, receive, send)


_endpoint = _McpEndpoint()
mcp_route = Route("/mcp", endpoint=AgentGate(_endpoint))


@asynccontextmanager
async def run_mcp_server() -> AsyncIterator[None]:
    """Serve /mcp for as long as the backend runs, if Agent access is turned on."""
    if not settings.MCP_ENABLED:
        yield
        return
    # log_level=None: anything else makes the SDK reconfigure our logging.
    server = AgentServer("Tasawar AI", instructions=_INSTRUCTIONS, log_level=None)
    register_tools(server)
    # Called for the session manager it creates; the app it returns isn't used.
    # Stateless, so any copy of the backend can answer any request.
    server.streamable_http_app(
        json_response=True,
        stateless_http=True,
        # The web frontend replaces Host with the backend's own, so checking it proves
        # nothing. Origin arrives unchanged, and only browsers send one.
        transport_security=TransportSecuritySettings(
            validate_host=False, allowed_origins=[public_origin()]
        ),
    )
    _endpoint.manager = server.session_manager
    async with _endpoint.manager.run():
        yield
