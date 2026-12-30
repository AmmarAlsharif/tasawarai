"""Links to our web pages, for an Agent to pass on to the User.

Built from the public address, never from the request: behind the web frontend a
request's Host is the backend's own.
"""

from uuid import UUID

from app.config import settings


def public_origin() -> str:
    return settings.MCP_PUBLIC_URL.removesuffix("/mcp")


def account_url() -> str:
    return f"{public_origin()}/account"


def brand_keys_url(brand_id: UUID | str) -> str:
    return f"{public_origin()}/{brand_id}/keys"


def brand_settings_url(brand_id: UUID | str) -> str:
    return f"{public_origin()}/{brand_id}/settings"
