"""How an Agent tool is declared, and the one way tools report errors.

A tool that can't do what was asked raises. Rules shared with the web app raise a
ServiceError; for anything only Agents run into, raise AgentToolError. Either way the
Agent gets the same shape, as JSON text in a tool result marked as an error:

    {"error": {"code", "message", "retryable", "fix_url"}}

``retryable`` says whether the same call can succeed later. ``fix_url`` is the page
where the User can fix the problem, or null.
"""

import inspect
import json
import logging
from collections.abc import Callable
from functools import wraps
from typing import Any
from uuid import UUID

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError
from mcp.shared.exceptions import MCPError
from mcp_types import CallToolResult, TextContent, ToolAnnotations
from pydantic import ValidationError

from app.agents.links import account_url, brand_keys_url, brand_settings_url
from app.services.errors import LogoRequiredError, NoActiveKeyError, ServiceError

logger = logging.getLogger(__name__)

# Where the User fixes a refusal that is about the Brand in the call's ``brand_id``.
_BRAND_FIX_PAGES: dict[type[ServiceError], Callable[[UUID], str]] = {
    LogoRequiredError: brand_settings_url,
    NoActiveKeyError: brand_keys_url,
}


class AgentToolError(Exception):
    """A refusal the Agent should read. All of it is shown to the Agent."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        fix_url: str | None = None,
    ) -> None:
        self.code = code
        self.message = message
        self.retryable = retryable
        self.fix_url = fix_url
        super().__init__(message)


class SpendingNotAllowedError(AgentToolError):
    """The Agent Connection has no Spending Permission."""

    def __init__(self) -> None:
        super().__init__(
            "NO_SPENDING_PERMISSION",
            "The user hasn't allowed this agent to generate images. "
            "They can allow it on the Account page.",
            fix_url=account_url(),
        )


def as_tool_error(refusal: ServiceError, brand_id: UUID | None) -> AgentToolError:
    """Put a shared rule's refusal the way Agents get it, with the page that fixes it."""
    fix_page = _BRAND_FIX_PAGES.get(type(refusal))
    return AgentToolError(
        refusal.code,
        refusal.message,
        fix_url=fix_page(brand_id) if fix_page else None,
    )


class AgentServer(MCPServer):
    """An MCP server that also reports arguments of the wrong shape as our errors.

    The SDK checks arguments before it runs a tool, so ``agent_tool`` never sees those.
    """

    async def call_tool(self, *args: Any, **kwargs: Any) -> Any:
        try:
            return await super().call_tool(*args, **kwargs)
        except UnexpectedToolError:  # a crash, even if its cause is a ValidationError
            raise
        except ToolError as exc:
            if not isinstance(exc.__cause__, ValidationError):
                raise
            return _error_result(
                AgentToolError("VALIDATION_ERROR", _explain(exc.__cause__))
            )


def _explain(invalid: ValidationError) -> str:
    """Name each bad argument and what is wrong with it."""
    return "; ".join(
        f"{'.'.join(map(str, error['loc']))}: {error['msg'].removeprefix('Value error, ')}"
        for error in invalid.errors()
    )


def agent_tool(server: MCPServer, annotations: ToolAnnotations) -> Callable:
    """Register a function as a tool, turning what it raises into an error result.

    Like ``server.tool``: the name, docstring and type hints describe the tool to the
    Agent. A plain function runs on a worker thread, so it may block; an async one runs
    on the event loop and must not.
    """

    def register(function: Callable) -> Callable:
        def failed(exc: Exception, arguments: dict) -> CallToolResult:
            return _error_result(_describe(exc, function, annotations, arguments))

        if inspect.iscoroutinefunction(function):

            @wraps(function)
            async def tool(**arguments: Any) -> Any:
                try:
                    return await function(**arguments)
                except MCPError:  # the SDK's own way to answer with a protocol error
                    raise
                except Exception as exc:
                    return failed(exc, arguments)

        else:

            @wraps(function)
            def tool(**arguments: Any) -> Any:
                try:
                    return function(**arguments)
                except MCPError:
                    raise
                except Exception as exc:
                    return failed(exc, arguments)

        server.tool(annotations=annotations)(tool)
        return tool

    return register


def _describe(
    exc: Exception, function: Callable, annotations: ToolAnnotations, arguments: dict
) -> AgentToolError:
    if isinstance(exc, AgentToolError):
        return exc
    if isinstance(exc, ServiceError):
        return as_tool_error(exc, arguments.get("brand_id"))
    logger.exception("Agent tool %s failed", function.__name__)
    # After a crash we can't say whether a change went through, so only reads may be
    # repeated blindly.
    return AgentToolError(
        "INTERNAL_ERROR",
        "Something went wrong on our side.",
        retryable=bool(annotations.read_only_hint),
    )


def _error_result(error: AgentToolError) -> CallToolResult:
    # Only as text: some clients check structured content against the tool's output
    # schema even when the result is an error, and would hide this one.
    body = {
        "code": error.code,
        "message": error.message,
        "retryable": error.retryable,
        "fix_url": error.fix_url,
    }
    return CallToolResult(
        is_error=True,
        content=[TextContent(type="text", text=json.dumps({"error": body}))],
    )
