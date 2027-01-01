"""The Agent tools. Every module here defines ``register(server)`` and is found by itself.

To add tools, add a module. Declare each one with ``agent_tool`` from
``app.agents.tooling``, which also turns errors into something the Agent can act on.
"""

from importlib import import_module
from pkgutil import iter_modules

from mcp.server.mcpserver import MCPServer


def register_tools(server: MCPServer) -> None:
    for module in iter_modules(__path__):
        import_module(f"{__name__}.{module.name}").register(server)
