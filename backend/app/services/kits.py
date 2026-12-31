"""Brand Kit rules shared by every way into the app."""

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from app.core.supabase import get_service_client
from app.models.kit import KitAnswers, KitResponse, KitStatusEnum
from app.services.brands import get_owned_brand
from app.services.errors import BrandKitBusyError
from app.services.kit_summary import derive_status, derive_summary

_UPDATE_ATTEMPTS = 5


def get_kit(brand_id: UUID, user_id: str) -> KitResponse:
    brand = get_owned_brand(brand_id, user_id)
    result = (
        get_service_client()
        .table("brand_kits")
        .select("*")
        .eq("brand_id", str(brand_id))
        .maybe_single()
        .execute()
    )
    row = result.data if result is not None else None
    return _row_to_response(brand, row)


def save_kit(brand_id: UUID, user_id: str, answers: KitAnswers) -> KitResponse:
    """Replace every answer in the Brand Kit with ``answers``."""
    before = get_kit(brand_id, user_id)
    result = (
        get_service_client()
        .table("brand_kits")
        .upsert(_new_row(before, answers), on_conflict="brand_id")
        .execute()
    )
    return _saved(before, result.data)


def update_kit(
    brand_id: UUID, user_id: str, changes: dict[str, Any]
) -> tuple[KitResponse, KitResponse]:
    """Change only the answers named in ``changes``, and return the Kit before and after.

    None clears an answer, as does an empty list of colors. Raises BrandKitBusyError,
    with nothing saved, if others keep saving the Kit at the same moments.
    """
    for _ in range(_UPDATE_ATTEMPTS):
        before = get_kit(brand_id, user_id)
        answers = KitAnswers.model_validate({**before.answers.model_dump(), **changes})
        rows = _write_if_unchanged(before, _new_row(before, answers))
        if rows:
            return before, _saved(before, rows)
    raise BrandKitBusyError


def _write_if_unchanged(before: KitResponse, row: dict) -> list[dict]:
    """Save the row unless someone else saved the Kit since ``before`` was read.

    Every save writes all the answers, so without this check two updates at once would
    undo each other. Returns no rows when nothing was saved.
    """
    table = get_service_client().table("brand_kits")
    if before.updated_at is None:
        query = table.upsert(row, on_conflict="brand_id", ignore_duplicates=True)
    else:
        query = (
            table.update(row)
            .eq("brand_id", before.brand_id)
            .eq("updated_at", before.updated_at.isoformat())
        )
    return query.execute().data


def _new_row(before: KitResponse, answers: KitAnswers) -> dict:
    values = answers.model_dump(mode="json")
    status = derive_status(**values)
    completed_at = None
    if status == KitStatusEnum.complete:
        completed_at = before.completed_at or datetime.now(timezone.utc)
    return {
        "brand_id": before.brand_id,
        **values,
        "summary": derive_summary(brand_name=before.brand_name, **values),
        "status": status.value,
        "completed_at": completed_at.isoformat() if completed_at else None,
    }


def _saved(before: KitResponse, rows: list[dict]) -> KitResponse:
    brand = {"id": before.brand_id, "name": before.brand_name}
    return _row_to_response(brand, rows[0] if rows else None)


def _empty_answers() -> KitAnswers:
    return KitAnswers(tagline=None, tone=None, audience=None, colors=[], avoid_words=None)


def _row_to_response(brand: dict, row: dict | None) -> KitResponse:
    if row is None:
        return KitResponse(
            brand_id=brand["id"],
            brand_name=brand["name"],
            answers=_empty_answers(),
            summary=None,
            status=KitStatusEnum.not_started,
            completed_at=None,
            updated_at=None,
        )
    answers = KitAnswers(
        tagline=row.get("tagline"),
        tone=row.get("tone"),
        audience=row.get("audience"),
        colors=row.get("colors") or [],
        avoid_words=row.get("avoid_words"),
    )
    return KitResponse(
        brand_id=brand["id"],
        brand_name=brand["name"],
        answers=answers,
        summary=row.get("summary"),
        status=row.get("status", KitStatusEnum.not_started),
        completed_at=row.get("completed_at"),
        updated_at=row.get("updated_at"),
    )
