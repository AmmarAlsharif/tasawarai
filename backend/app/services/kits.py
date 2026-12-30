"""Brand Kit rules shared by every way into the app."""

from datetime import datetime, timezone
from uuid import UUID

from app.core.supabase import get_service_client
from app.models.kit import KitAnswers, KitResponse, KitStatusEnum
from app.services.brands import get_owned_brand
from app.services.kit_summary import derive_status, derive_summary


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
    brand = get_owned_brand(brand_id, user_id)
    client = get_service_client()

    existing_result = (
        client.table("brand_kits")
        .select("status, completed_at")
        .eq("brand_id", str(brand_id))
        .maybe_single()
        .execute()
    )
    existing = existing_result.data if existing_result is not None else None

    new_status = derive_status(
        tagline=answers.tagline,
        tone=answers.tone.value if answers.tone else None,
        audience=answers.audience,
        colors=answers.colors,
        avoid_words=answers.avoid_words,
    )
    summary = derive_summary(
        brand_name=brand["name"],
        tagline=answers.tagline,
        tone=answers.tone.value if answers.tone else None,
        audience=answers.audience,
        colors=answers.colors,
        avoid_words=answers.avoid_words,
    )
    now = datetime.now(timezone.utc)
    if new_status == KitStatusEnum.complete:
        if (
            existing
            and existing.get("status") == KitStatusEnum.complete.value
            and existing.get("completed_at") is not None
        ):
            completed_at = existing["completed_at"]
        else:
            completed_at = now.isoformat()
    else:
        completed_at = None

    payload = {
        "brand_id": str(brand_id),
        "tagline": answers.tagline,
        "tone": answers.tone.value if answers.tone else None,
        "audience": answers.audience,
        "colors": answers.colors,
        "avoid_words": answers.avoid_words,
        "summary": summary,
        "status": new_status.value,
        "completed_at": completed_at,
    }
    result = (
        client.table("brand_kits")
        .upsert(payload, on_conflict="brand_id")
        .execute()
    )
    row = result.data[0] if result.data else None
    return _row_to_response(brand, row)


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
