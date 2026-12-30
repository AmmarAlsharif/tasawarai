"""The check every request to /mcp passes before it reaches the MCP server."""

import logging

from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.agents.context import reset_connection, set_connection
from app.agents.discovery import resource_metadata_url
from app.agents.links import account_url
from app.config import settings
from app.core.auth import InvalidAgentTokenError, resolve_profile, verify_agent_token
from app.models.agent_connection import AgentConnection
from app.services import agent_connections
from app.services.agent_connections import AgentDisconnectedError

logger = logging.getLogger(__name__)


class AgentGate:
    """Lets a request through only with a valid token and a live Agent Connection.

    The SDK's own token check isn't used: it can only answer 401, which tells an Agent
    to sign in again. That can't help when it was disconnected or when we can't check.
    """

    def __init__(self, inner: ASGIApp) -> None:
        self._inner = inner

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not settings.MCP_ENABLED:
            return await JSONResponse({"detail": "Not Found"}, 404)(scope, receive, send)

        scheme, _, token = Headers(scope=scope).get("authorization", "").partition(" ")
        if scheme.lower() != "bearer":
            return await _sign_in_needed()(scope, receive, send)

        try:
            connection = await run_in_threadpool(_connect, token.strip())
        except InvalidAgentTokenError:
            return await _sign_in_needed("invalid_token")(scope, receive, send)
        except AgentDisconnectedError:
            return await _disconnected()(scope, receive, send)
        except Exception:
            # Clerk's keys or our database are out of reach. Never let that mean access.
            logger.exception("Could not check an Agent's access")
            return await _cannot_check()(scope, receive, send)

        reset_token = set_connection(connection)
        try:
            await self._inner(scope, receive, send)
        finally:
            reset_connection(reset_token)


def _connect(token: str) -> AgentConnection:
    claims = verify_agent_token(token)
    return agent_connections.record_use(
        resolve_profile(claims.clerk_user_id), claims.client_id
    )


def _sign_in_needed(error: str | None = None) -> JSONResponse:
    """The standard answer (RFC 9728) that lets an Agent discover where to sign in."""
    challenge = f'Bearer resource_metadata="{resource_metadata_url()}"'
    if error is not None:
        challenge += f', error="{error}"'
    return JSONResponse(
        {
            "error": error or "authentication_required",
            "error_description": "Sign in to Tasawar AI to continue.",
        },
        401,
        headers={"WWW-Authenticate": challenge},
    )


def _disconnected() -> JSONResponse:
    return JSONResponse(
        {
            "error": "access_denied",
            "error_description": (
                "The user disconnected this agent, and signing in again won't help. "
                f"Only the user can allow it again, at {account_url()}"
            ),
        },
        403,
    )


def _cannot_check() -> JSONResponse:
    return JSONResponse(
        {
            "error": "temporarily_unavailable",
            "error_description": "Access can't be checked right now. Try again shortly.",
        },
        503,
        headers={"Retry-After": "5"},
    )
