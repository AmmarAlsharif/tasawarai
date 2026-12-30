"""Generation rules shared by every way into the app.

Making an image takes three steps, so that a caller can answer before the image
is ready: ``check_generation``, ``create_generation``, then ``run_generation``.
"""

import asyncio
import base64
import json
import logging
from binascii import Error as BinasciiError
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID, uuid4

from app.config import settings
from app.core.supabase import get_service_client
from app.core.vault import read_secret
from app.models.generation import (
    GenerateRequest,
    GenerationDetailResponse,
    GenerationHistoryItem,
    GenerationHistoryPage,
    GenerationHistoryStatusEnum,
    GenerationResponse,
    LogoModeEnum,
    ProviderEnum,
)
from app.services.brands import get_owned_brand
from app.services.error_mapping import ERROR_USER_MESSAGES, classify_provider_error
from app.services.errors import (
    GenerationCrashedError,
    GenerationNotFoundError,
    InvalidHistoryQueryError,
    LogoRequiredError,
    NoActiveKeyError,
    ProviderFailedError,
    ServiceError,
)
from app.services.postprocess import resize_to_preset
from app.services.presets import (
    MODEL_FOR_PROVIDER,
    PLATFORM_PRESETS,
    PRESET_TO_ASPECT_RATIO,
    build_download_filename,
)
from app.services.prompt_composer import BrandContext, build_platform_context, compose_full_prompt
from app.services.providers.base import ProviderError, ProviderResult
from app.services.providers.gemini_image import gemini_generate
from app.services.providers.openai_image import openai_generate
from app.services.watermark import apply_watermark

logger = logging.getLogger(__name__)

HISTORY_PAGE_SIZE = 24

PROMPT_EXCERPT_LENGTH = 120

UNFINISHED_STATUSES = ["pending", "processing"]

_VALID_HISTORY_STATUSES = {s.value for s in GenerationHistoryStatusEnum}
_VALID_HISTORY_PROVIDERS = {p.value for p in ProviderEnum}


@dataclass(frozen=True, slots=True)
class CheckedGeneration:
    """A request that passed ``check_generation``, with what the later steps need."""

    request: GenerateRequest
    brand: dict
    active_key: dict
    brand_context: BrandContext | None


def check_generation(
    brand_id: UUID, user_id: str, request: GenerateRequest
) -> CheckedGeneration:
    """Refuse a request that can't succeed, before anything is stored or charged."""
    brand = get_owned_brand(brand_id, user_id)
    if _needs_stamp(request) and not brand.get("logo_path"):
        raise LogoRequiredError
    return CheckedGeneration(
        request=request,
        brand=brand,
        active_key=_get_active_key(brand_id, request.provider.value),
        brand_context=_get_brand_kit_context(brand_id, brand["name"]),
    )


def create_generation(checked: CheckedGeneration) -> UUID:
    """Store the Generation as pending and return its id."""
    request = checked.request
    generation_id = uuid4()
    width, height, _label = PLATFORM_PRESETS[request.platform_preset.value]
    get_service_client().table("generations").insert(
        {
            "id": str(generation_id),
            "brand_id": checked.brand["id"],
            "prompt": request.prompt,
            "provider": request.provider.value,
            "model": MODEL_FOR_PROVIDER[request.provider.value],
            "platform_preset": request.platform_preset.value,
            "width": width,
            "height": height,
            "logo_mode": request.logo_mode.value,
            "status": "pending",
        }
    ).execute()
    return generation_id


async def run_generation(
    checked: CheckedGeneration, generation_id: UUID
) -> GenerationResponse:
    """Make the image and store the outcome.

    A failure is stored on the Generation, then raised as ProviderFailedError or
    GenerationCrashedError. If the Generation was marked failed or deleted
    meanwhile, the outcome is dropped, and that failure or a
    GenerationNotFoundError is raised.
    """
    request = checked.request
    brand = checked.brand
    brand_id = brand["id"]
    width, height, _label = PLATFORM_PRESETS[request.platform_preset.value]
    aspect_ratio = PRESET_TO_ASPECT_RATIO[request.platform_preset.value]
    model = MODEL_FOR_PROVIDER[request.provider.value]
    client = get_service_client()

    logger.info(
        "generate start generation_id=%s brand_id=%s provider=%s preset=%s logo_mode=%s",
        generation_id, brand_id, request.provider.value,
        request.platform_preset.value, request.logo_mode.value,
    )

    image_path = generation_image_path(brand_id, generation_id)
    upload_started = False
    try:
        # Checked before the Provider is called, so that nobody pays for nothing.
        if _update_unfinished(generation_id, {"status": "processing"}) is None:
            raise _ended_early(generation_id)

        full_prompt = compose_full_prompt(
            user_prompt=request.prompt,
            brand_context=checked.brand_context,
            platform=build_platform_context(
                preset_id=request.platform_preset.value,
                width=width,
                height=height,
                aspect_ratio=aspect_ratio,
            ),
            logo_mode=request.logo_mode.value,
            brand_has_logo=bool(brand.get("logo_path")),
        )

        api_key = read_secret(checked.active_key["vault_secret_id"])
        if not api_key:
            raise ProviderError("INVALID_KEY", ERROR_USER_MESSAGES["INVALID_KEY"])

        try:
            if request.provider is ProviderEnum.openai:
                result: ProviderResult = await asyncio.wait_for(
                    openai_generate(
                        api_key=api_key,
                        prompt=full_prompt,
                        width=width,
                        height=height,
                        model=model,
                    ),
                    timeout=120.0,
                )
            else:
                result = await asyncio.wait_for(
                    asyncio.to_thread(
                        gemini_generate,
                        api_key=api_key,
                        prompt=full_prompt,
                        aspect_ratio=aspect_ratio,
                        model=model,
                    ),
                    timeout=120.0,
                )
        except asyncio.TimeoutError as exc:
            raise ProviderError(
                "TIMEOUT",
                "The request took too long to complete. Please try again.",
            ) from exc
        except ProviderError:
            raise
        except Exception as exc:
            code, user_msg = classify_provider_error(exc)
            # Providers can echo the key in error text, so redact it before logging.
            logger.warning(
                "provider error code=%s provider=%s model=%s generation_id=%s: %s: %s",
                code, request.provider.value, model, generation_id,
                type(exc).__name__, str(exc).replace(api_key, "<redacted>")[:1000],
            )
            raise ProviderError(code, user_msg) from exc

        image_bytes = resize_to_preset(result.image_bytes, width, height)

        if _needs_stamp(request):
            logo_bytes = client.storage.from_(settings.STORAGE_BUCKET).download(
                brand["logo_path"]
            )
            image_bytes = apply_watermark(image_bytes, logo_bytes)

        upload_started = True
        client.storage.from_(settings.STORAGE_BUCKET).upload(
            image_path,
            image_bytes,
            {"content-type": "image/png", "upsert": "false"},
        )

        now_iso = datetime.now(timezone.utc).isoformat()
        row = _update_unfinished(
            generation_id,
            {
                "status": "succeeded",
                "image_path": image_path,
                "provider_request_id": result.request_id,
                "completed_at": now_iso,
            },
        )

        try:
            client.table("provider_keys").update({"last_used_at": now_iso}).eq(
                "id", checked.active_key["id"]
            ).execute()
        except Exception:
            logger.warning(
                "Failed to update last_used_at for key %s (non-critical)",
                checked.active_key["id"],
            )

        if row is None:
            _discard_unused_image(generation_id, image_path)
            raise _ended_early(generation_id)
        logger.info(
            "generate success generation_id=%s brand_id=%s",
            generation_id, brand_id,
        )
        return _build_response(row, brand["name"])

    except ServiceError as e:
        logger.info(
            "generate outcome dropped code=%s generation_id=%s brand_id=%s",
            e.code, generation_id, brand_id,
        )
        raise
    except ProviderError as e:
        _mark_failed(generation_id, e.code, e.user_message)
        logger.info(
            "generate failed code=%s generation_id=%s brand_id=%s",
            e.code, generation_id, brand_id,
        )
        raise ProviderFailedError(e.code, e.user_message) from e
    except Exception as e:
        logger.exception(
            "generate pipeline unexpected error generation_id=%s brand_id=%s",
            generation_id, brand_id,
        )
        _mark_failed(
            generation_id, "INTERNAL_ERROR", "Internal error"
        )
        if upload_started:
            _discard_unused_image(generation_id, image_path)
        raise GenerationCrashedError from e


def fail_lost_generations(user_id: str) -> None:
    """Mark the User's Generations still unfinished after 5 minutes as failed.

    Call this before reading Generations: nothing else notices the ones that a
    restart cut short. The rule itself is a database function, so that database
    steps can apply it too.
    """
    get_service_client().rpc("fail_lost_generations", {"p_user_id": user_id}).execute()


def list_generations(
    brand_id: UUID,
    user_id: str,
    provider: str | None = None,
    status: str | None = None,
    cursor: str | None = None,
) -> GenerationHistoryPage:
    """Return one page of the Brand's finished Generations, newest first."""
    get_owned_brand(brand_id, user_id)

    if provider is not None and provider not in _VALID_HISTORY_PROVIDERS:
        raise InvalidHistoryQueryError(f"Invalid provider filter: {provider}")
    if status is not None and status not in _VALID_HISTORY_STATUSES:
        raise InvalidHistoryQueryError(f"Invalid status filter: {status}")

    fail_lost_generations(user_id)
    client = get_service_client()
    query = (
        client.table("generations")
        .select("*")
        .eq("brand_id", str(brand_id))
        .in_("status", ["succeeded", "failed"])
    )

    if provider:
        query = query.eq("provider", provider)
    if status:
        query = query.eq("status", status)

    if cursor:
        cursor_created_at, cursor_id = _decode_cursor(cursor)
        query = query.or_(
            f"created_at.lt.{cursor_created_at},"
            f"and(created_at.eq.{cursor_created_at},id.lt.{cursor_id})"
        )

    query = query.order("created_at", desc=True).order("id", desc=True).limit(HISTORY_PAGE_SIZE + 1)

    result = query.execute()
    rows = result.data or []

    has_next = len(rows) > HISTORY_PAGE_SIZE
    if has_next:
        rows = rows[:HISTORY_PAGE_SIZE]

    items = [_build_history_item(row) for row in rows]

    next_cursor = None
    if has_next and rows:
        last = rows[-1]
        next_cursor = _encode_cursor(last["created_at"], last["id"])

    logger.info(
        "history list brand_id=%s provider=%s status=%s cursor=%s returned=%d has_next=%s",
        brand_id, provider, status, bool(cursor), len(items), has_next,
    )

    return GenerationHistoryPage(
        items=items,
        next_cursor=next_cursor,
        page_size=HISTORY_PAGE_SIZE,
    )


def get_finished_generation(
    brand_id: UUID, user_id: str, generation_id: UUID
) -> GenerationDetailResponse:
    brand = get_owned_brand(brand_id, user_id)
    fail_lost_generations(user_id)
    row = find_generation(brand_id, generation_id)

    # History exposes only terminal generations. A non-terminal row (pending/
    # processing, so still under way) would fail
    # GenerationDetailResponse's status enum, so treat it as not-found here.
    if row["status"] not in ("succeeded", "failed"):
        raise GenerationNotFoundError

    logger.info(
        "history detail brand_id=%s generation_id=%s status=%s",
        brand_id, generation_id, row.get("status"),
    )
    return _build_detail_response(row, brand["name"])


def find_generation(brand_id: UUID, generation_id: UUID) -> dict:
    """Return the Generation's row, finished or not.

    Doesn't check who owns the Brand: call ``get_owned_brand`` first. To report
    its status, call ``fail_lost_generations`` first too.
    """
    result = (
        get_service_client()
        .table("generations")
        .select("*")
        .eq("id", str(generation_id))
        .eq("brand_id", str(brand_id))
        .maybe_single()
        .execute()
    )
    if result is None or result.data is None:
        raise GenerationNotFoundError
    return result.data


def generation_image_path(brand_id: UUID | str, generation_id: UUID | str) -> str:
    """Where the Generation's image is stored, if it gets one."""
    return f"brands/{brand_id}/generations/{generation_id}.png"


def _needs_stamp(request: GenerateRequest) -> bool:
    return request.logo_mode in (LogoModeEnum.watermark, LogoModeEnum.both)


def _get_active_key(brand_id: UUID, provider: str) -> dict:
    client = get_service_client()
    result = (
        client.table("provider_keys")
        .select("*")
        .eq("brand_id", str(brand_id))
        .eq("provider", provider)
        .eq("is_active", True)
        .maybe_single()
        .execute()
    )
    if result is None or result.data is None:
        raise NoActiveKeyError(provider)
    return result.data


def _get_brand_kit_context(brand_id: UUID, brand_name: str) -> BrandContext | None:
    """Fetch raw brand kit fields for a complete kit, or None."""
    client = get_service_client()
    result = (
        client.table("brand_kits")
        .select("tagline, tone, audience, colors, avoid_words, status")
        .eq("brand_id", str(brand_id))
        .maybe_single()
        .execute()
    )
    if result is None or result.data is None:
        return None
    row = result.data
    if row.get("status") != "complete":
        return None
    return BrandContext(
        name=brand_name,
        tagline=row.get("tagline"),
        tone=row.get("tone"),
        audience=row.get("audience"),
        colors=row.get("colors") or [],
        avoid_words=row.get("avoid_words"),
    )


def _update_unfinished(generation_id: UUID, values: dict) -> dict | None:
    """Update the Generation and return its row, or None if it ended or was deleted."""
    updated = (
        get_service_client()
        .table("generations")
        .update(values)
        .eq("id", str(generation_id))
        .in_("status", UNFINISHED_STATUSES)
        .execute()
    )
    return updated.data[0] if updated.data else None


def _mark_failed(generation_id: UUID, code: str, message: str) -> None:
    _update_unfinished(
        generation_id,
        {
            "status": "failed",
            "error_code": code,
            "error_message": (message or "")[:1000],
            "completed_at": datetime.now(timezone.utc).isoformat(),
        },
    )


def _find_outcome(generation_id: UUID) -> dict | None:
    rows = (
        get_service_client()
        .table("generations")
        .select("status, error_code, error_message")
        .eq("id", str(generation_id))
        .execute()
        .data
    )
    return rows[0] if rows else None


def _ended_early(generation_id: UUID) -> ServiceError:
    """What to raise for a Generation that ended or was deleted before its run did."""
    outcome = _find_outcome(generation_id)
    if outcome is None:
        return GenerationNotFoundError()
    if outcome["status"] == "failed":
        return ProviderFailedError(outcome["error_code"], outcome["error_message"])
    return GenerationCrashedError()


def _discard_unused_image(generation_id: UUID, image_path: str) -> None:
    """Remove the stored image unless the Generation turns out to have succeeded.

    A database call that raised may still have been carried out, so look first.
    """
    try:
        outcome = _find_outcome(generation_id)
        if outcome is None or outcome["status"] != "succeeded":
            get_service_client().storage.from_(settings.STORAGE_BUCKET).remove(
                [image_path]
            )
    except Exception:
        logger.exception(
            "Failed to remove unused image generation_id=%s path=%s",
            generation_id, image_path,
        )


def _derive_download_filename(image_url: str | None, row: dict, brand_name: str) -> str | None:
    if not image_url or not row.get("completed_at"):
        return None
    completed_at = row["completed_at"]
    if isinstance(completed_at, str):
        completed_at = datetime.fromisoformat(completed_at.replace("Z", "+00:00"))
    return build_download_filename(
        brand_name=brand_name,
        preset_identifier=row["platform_preset"],
        completed_at=completed_at,
    )


def _build_response(row: dict, brand_name: str) -> GenerationResponse:
    image_url = _build_public_image_url(row.get("image_path"))
    return GenerationResponse(
        id=row["id"],
        prompt=row["prompt"],
        provider=row["provider"],
        model=row["model"],
        platform_preset=row["platform_preset"],
        width=row["width"],
        height=row["height"],
        logo_mode=row["logo_mode"],
        status=row["status"],
        image_url=image_url,
        download_filename=_derive_download_filename(image_url, row, brand_name),
        error_code=row.get("error_code"),
        error_message=row.get("error_message"),
        created_at=row["created_at"],
        completed_at=row.get("completed_at"),
    )


def _build_public_image_url(image_path: str | None) -> str | None:
    if not image_path:
        return None
    return (
        f"{settings.SUPABASE_URL}/storage/v1/object/public/"
        f"{settings.STORAGE_BUCKET}/{image_path}"
    )


def _build_prompt_excerpt(prompt: str) -> str:
    if len(prompt) <= PROMPT_EXCERPT_LENGTH:
        return prompt
    return prompt[: PROMPT_EXCERPT_LENGTH - 1].rstrip() + "…"


def _encode_cursor(created_at: str, row_id: str) -> str:
    payload = json.dumps({"c": created_at, "i": row_id}, separators=(",", ":"))
    return base64.urlsafe_b64encode(payload.encode()).decode()


def _decode_cursor(cursor: str) -> tuple[str, str]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode()).decode()
    except (BinasciiError, UnicodeDecodeError):
        raise InvalidHistoryQueryError("Invalid cursor")
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        raise InvalidHistoryQueryError("Invalid cursor")
    if not isinstance(payload, dict) or "c" not in payload or "i" not in payload:
        raise InvalidHistoryQueryError("Invalid cursor")
    created_at = payload["c"]
    row_id = payload["i"]
    if not isinstance(created_at, str) or not isinstance(row_id, str):
        raise InvalidHistoryQueryError("Invalid cursor")
    try:
        parsed_created_at = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
        parsed_id = UUID(row_id)
    except ValueError:
        raise InvalidHistoryQueryError("Invalid cursor")
    return parsed_created_at.isoformat(), str(parsed_id)


def _build_history_item(row: dict) -> GenerationHistoryItem:
    image_url = _build_public_image_url(row.get("image_path"))
    error_message = row.get("error_message") if row.get("status") == "failed" else None
    return GenerationHistoryItem(
        id=row["id"],
        prompt_excerpt=_build_prompt_excerpt(row["prompt"]),
        provider=row["provider"],
        model=row["model"],
        platform_preset=row["platform_preset"],
        width=row["width"],
        height=row["height"],
        logo_mode=row["logo_mode"],
        status=row["status"],
        image_url=image_url,
        error_message=error_message,
        created_at=row["created_at"],
        completed_at=row.get("completed_at"),
    )


def _build_detail_response(row: dict, brand_name: str) -> GenerationDetailResponse:
    image_url = _build_public_image_url(row.get("image_path"))
    return GenerationDetailResponse(
        id=row["id"],
        prompt=row["prompt"],
        provider=row["provider"],
        model=row["model"],
        platform_preset=row["platform_preset"],
        width=row["width"],
        height=row["height"],
        logo_mode=row["logo_mode"],
        status=row["status"],
        provider_request_id=row.get("provider_request_id"),
        image_url=image_url,
        download_filename=_derive_download_filename(image_url, row, brand_name),
        error_code=row.get("error_code"),
        error_message=row.get("error_message"),
        created_at=row["created_at"],
        completed_at=row.get("completed_at"),
    )
