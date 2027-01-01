"""Brand rules shared by every way into the app."""

from collections.abc import Iterator
from contextlib import contextmanager
from urllib.parse import urlencode
from uuid import UUID

from postgrest.exceptions import APIError

from app.config import settings
from app.core.supabase import get_service_client
from app.models.brand import BrandListItem, BrandName, BrandResponse
from app.services.errors import BrandNotFoundError, DuplicateBrandNameError


def get_owned_brand(brand_id: UUID, user_id: str) -> dict:
    """Return the Brand's row, or raise BrandNotFoundError if the User doesn't own it.

    This is the only ownership check, and the service client bypasses row-level
    security, so call it before touching anything that belongs to a Brand.
    """
    result = (
        get_service_client()
        .table("brands")
        .select("*")
        .eq("id", str(brand_id))
        .eq("owner_user_id", user_id)
        .maybe_single()
        .execute()
    )
    if result is None or result.data is None:
        raise BrandNotFoundError
    return result.data


def list_brands(user_id: str) -> list[BrandListItem]:
    client = get_service_client()
    result = (
        client.table("brands")
        .select("*")
        .eq("owner_user_id", user_id)
        .order("created_at", desc=True)
        .execute()
    )
    rows = result.data or []
    kit_statuses: dict[str, str] = {}
    if rows:
        kit_result = (
            client.table("brand_kits")
            .select("brand_id, status")
            .in_("brand_id", [row["id"] for row in rows])
            .execute()
        )
        kit_statuses = {k["brand_id"]: k["status"] for k in kit_result.data or []}

    return [
        BrandListItem(
            id=row["id"],
            name=row["name"],
            logo_url=build_logo_url(row.get("logo_path"), row.get("updated_at")),
            kit_status=kit_statuses.get(row["id"], "not_started"),
            created_at=row["created_at"],
        )
        for row in rows
    ]


def get_brand(brand_id: UUID, user_id: str) -> BrandResponse:
    return _with_kit_status(get_owned_brand(brand_id, user_id))


def create_brand(user_id: str, name: BrandName) -> BrandResponse:
    """Create a Brand. ``name`` must already be validated as a BrandName."""
    with _duplicate_name_refused():
        result = (
            get_service_client()
            .table("brands")
            .insert({"owner_user_id": user_id, "name": name})
            .execute()
        )
    return _with_kit_status(result.data[0])


def rename_brand(brand_id: UUID, user_id: str, name: BrandName) -> BrandResponse:
    """Rename a Brand. ``name`` must already be validated as a BrandName."""
    brand = get_owned_brand(brand_id, user_id)
    if name == brand["name"]:
        return _with_kit_status(brand)
    with _duplicate_name_refused():
        result = (
            get_service_client()
            .table("brands")
            .update({"name": name})
            .eq("id", str(brand_id))
            .execute()
        )
    return _with_kit_status(result.data[0])


def build_logo_url(logo_path: str | None, updated_at: str | None = None) -> str | None:
    if logo_path is None:
        return None
    logo_url = f"{settings.SUPABASE_URL}/storage/v1/object/public/{settings.STORAGE_BUCKET}/{logo_path}"
    if updated_at:
        return f"{logo_url}?{urlencode({'v': updated_at})}"
    return logo_url


@contextmanager
def _duplicate_name_refused() -> Iterator[None]:
    try:
        yield
    except APIError as e:
        if "uq_brands_owner_name_ci" in str(e) or "duplicate key" in str(e):
            raise DuplicateBrandNameError from e
        raise


def _with_kit_status(row: dict) -> BrandResponse:
    result = (
        get_service_client()
        .table("brand_kits")
        .select("status")
        .eq("brand_id", row["id"])
        .maybe_single()
        .execute()
    )
    has_kit = result is not None and result.data is not None
    return BrandResponse(
        id=row["id"],
        name=row["name"],
        logo_url=build_logo_url(row.get("logo_path"), row.get("updated_at")),
        kit_status=result.data["status"] if has_kit else "not_started",
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )
