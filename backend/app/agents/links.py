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


_BRAND_FIX_PAGES = {
    "INVALID_KEY": brand_keys_url,
    "LOGO_REQUIRED": brand_settings_url,
    "LOGO_UNREADABLE": brand_settings_url,
    "NO_ACTIVE_KEY": brand_keys_url,
}


def brand_fix_url(error_code: str | None, brand_id: UUID | str | None) -> str | None:
    """The page where the User fixes this problem with the Brand, if there is one."""
    page = _BRAND_FIX_PAGES.get(error_code)
    return page(brand_id) if page else None
