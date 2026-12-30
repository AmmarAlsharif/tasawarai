"""The public document that tells an Agent where to sign in (RFC 9728)."""

from fastapi import APIRouter, HTTPException

from app.agents.links import public_origin
from app.config import settings

_PATH = "/.well-known/oauth-protected-resource"

router = APIRouter(include_in_schema=False)


def resource_metadata_url() -> str:
    return f"{public_origin()}{_PATH}/mcp"


@router.get(f"{_PATH}/mcp")
@router.get(_PATH)
async def resource_metadata() -> dict:
    if not settings.MCP_ENABLED:
        raise HTTPException(status_code=404, detail="Not Found")
    # The addresses are compared as exact strings, so they must not pass through a URL
    # type that would add a slash.
    return {
        "resource": settings.MCP_PUBLIC_URL,
        "authorization_servers": [settings.CLERK_ISSUER],
        "bearer_methods_supported": ["header"],
        "scopes_supported": ["profile"],
        "resource_name": "Tasawar AI",
    }
