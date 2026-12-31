"""Generation rules shared by every way into the app.

Making an image takes three steps, so that a caller can answer before the image
is ready: ``check_generation``, ``create_generation``, then ``run_generation``.
"""

import asyncio
import base64
import json
import logging
from binascii import Error as BinasciiError
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID, uuid4

from PIL import Image
from starlette.concurrency import run_in_threadpool
from storage3.exceptions import StorageException

from app.config import settings
from app.core.storage import is_missing_file_error
from app.core.supabase import get_service_client
from app.core.vault import read_secret
from app.models.agent_connection import AgentConnection
from app.models.generation import (
    GenerateRequest,
    GenerationDetailResponse,
    GenerationHistoryItem,
    GenerationHistoryPage,
    GenerationHistoryStatusEnum,
    GenerationListItem,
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
    LogoUnreadableError,
    NoActiveKeyError,
    ProviderFailedError,
    ServiceError,
)
from app.services.kit_summary import KitStatusEnum
from app.services.kits import get_kit
from app.services.postprocess import make_preview, resize_to_preset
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
from app.services.watermark import apply_watermark, read_logo

logger = logging.getLogger(__name__)

HISTORY_PAGE_SIZE = 24

PROMPT_EXCERPT_LENGTH = 120

# A Generation's row, with the Agent Connection that started it.
_ROW_WITH_AGENT = "*, agent_connections(name)"

UNFINISHED_STATUSES = ["pending", "processing"]
FINISHED_STATUSES = [s.value for s in GenerationHistoryStatusEnum]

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
    _check_logo(brand, request.logo_mode)
    return CheckedGeneration(
        request=request,
        brand=brand,
        active_key=_get_active_key(brand_id, request.provider.value),
        brand_context=_get_brand_kit_context(brand_id, brand["name"]),
    )


@dataclass(frozen=True, slots=True)
class GenerationOptions:
    """What the Brand can use now, and the refusals ``check_generation`` would raise."""

    providers: list[ProviderEnum]
    logo_modes: list[LogoModeEnum]
    kit_status: KitStatusEnum
    refusals: list[ServiceError]


def get_generation_options(brand_id: UUID, user_id: str) -> GenerationOptions:
    """Run the checks of ``check_generation`` for every Provider and Logo Mode."""
    brand = get_owned_brand(brand_id, user_id)
    refusals: list[ServiceError] = []

    providers = []
    for provider in ProviderEnum:
        try:
            _get_active_key(brand_id, provider.value)
            providers.append(provider)
        except NoActiveKeyError as refusal:
            refusals.append(refusal)

    logo_modes = []
    logo_refusal = None
    for logo_mode in LogoModeEnum:
        try:
            _check_logo(brand, logo_mode)
            logo_modes.append(logo_mode)
        except LogoRequiredError as refusal:
            logo_refusal = refusal  # the same for every mode, so reported once
    if logo_refusal is not None:
        refusals.append(logo_refusal)

    return GenerationOptions(
        providers=providers,
        logo_modes=logo_modes,
        kit_status=get_kit(brand_id, user_id).status,
        refusals=refusals,
    )


def create_generation(checked: CheckedGeneration) -> UUID:
    """Store the Generation as pending and return its id."""
    values = _new_generation_values(checked)
    get_service_client().table("generations").insert(
        {**values, "status": "pending"}
    ).execute()
    return UUID(values["id"])


AgentStartOutcome = Literal[
    "created",
    "existing",
    "no_spending_permission",
    "disconnected",
    "brand_not_found",
    "daily_limit",
    "unfinished_limit",
]


@dataclass(frozen=True, slots=True)
class AgentGenerationStart:
    """What the database made of an Agent's request.

    Only "created" and "existing" come with the Generation's row, and only a reached
    Agent Limit with when to try again.
    """

    outcome: AgentStartOutcome
    row: dict | None
    retry_at: datetime | None
    retry_in_seconds: int | None


def create_agent_generation(
    checked: CheckedGeneration, connection: AgentConnection, request_id: str
) -> AgentGenerationStart:
    """Store an Agent's Generation as pending, unless the database refuses it.

    One atomic step (migration 00020), so simultaneous requests can't get past it.
    Only "created" may be followed by running the Generation.
    """
    result = (
        get_service_client()
        .rpc(
            "start_agent_generation",
            {
                "p_request": {
                    **_new_generation_values(checked),
                    "agent_user_id": connection.user_id,
                    "agent_connection_id": connection.id,
                    "agent_request_id": request_id,
                    "max_unfinished": settings.AGENT_MAX_UNFINISHED_GENERATIONS,
                    "max_daily": settings.AGENT_MAX_DAILY_GENERATIONS,
                }
            },
        )
        .execute()
        .data
    )
    retry_at = result.get("retry_at")
    return AgentGenerationStart(
        outcome=result["outcome"],
        row=result.get("generation"),
        retry_at=datetime.fromisoformat(retry_at) if retry_at else None,
        retry_in_seconds=result.get("retry_in_seconds"),
    )


def find_agent_generation(user_id: str, request_id: str) -> dict | None:
    """Return the row the User's Agents created with this request identifier, if any."""
    fail_lost_generations(user_id)
    rows = (
        get_service_client()
        .table("generations")
        .select("*")
        .eq("agent_user_id", user_id)
        .eq("agent_request_id", request_id)
        .execute()
        .data
    )
    return rows[0] if rows else None


def is_same_request(row: dict, brand_id: UUID, request: GenerateRequest) -> bool:
    """Whether the Generation was made from these details. Its model may differ."""
    return (
        row["brand_id"] == str(brand_id)
        and row["prompt"] == request.prompt
        and row["provider"] == request.provider.value
        and row["platform_preset"] == request.platform_preset.value
        and row["logo_mode"] == request.logo_mode.value
    )


def _new_generation_values(checked: CheckedGeneration) -> dict:
    request = checked.request
    width, height, _label = PLATFORM_PRESETS[request.platform_preset.value]
    return {
        "id": str(uuid4()),
        "brand_id": checked.brand["id"],
        "prompt": request.prompt,
        "provider": request.provider.value,
        "model": MODEL_FOR_PROVIDER[request.provider.value],
        "platform_preset": request.platform_preset.value,
        "width": width,
        "height": height,
        "logo_mode": request.logo_mode.value,
    }


# The event loop only keeps weak references to tasks, so without this a Generation
# could be garbage-collected midway.
_background_runs: set[asyncio.Task] = set()


def run_in_background(checked: CheckedGeneration, generation_id: UUID) -> None:
    """Run the Generation without waiting for it. Call this on the event loop.

    The outcome is only stored, never raised. If the backend stops first, the
    Generation is lost (see docs/adr/0002-generations-run-in-process.md).
    """
    task = asyncio.create_task(_run_quietly(checked, generation_id))
    _background_runs.add(task)
    task.add_done_callback(_background_runs.discard)


async def _run_quietly(checked: CheckedGeneration, generation_id: UUID) -> None:
    try:
        await run_generation(checked, generation_id)
    except ServiceError:
        pass  # already stored and logged
    except Exception as exc:
        # No traceback: it would include the Provider's error, which can echo the key.
        logger.error(
            "background run broke generation_id=%s: %s: %s",
            generation_id, type(exc).__name__, exc,
        )


async def run_generation(
    checked: CheckedGeneration, generation_id: UUID
) -> GenerationResponse:
    """Make the image and store the outcome.

    A failure is stored on the Generation, then raised as ProviderFailedError,
    LogoRequiredError, LogoUnreadableError or GenerationCrashedError. If the
    Generation was marked failed or deleted meanwhile, the outcome is dropped, and
    that failure or a GenerationNotFoundError is raised.

    Database, storage and image work runs on worker threads, because other requests
    share the event loop. Not with asyncio.to_thread: slow Gemini calls can fill up
    its threads.
    """
    request = checked.request
    brand = checked.brand
    brand_id = brand["id"]

    logger.info(
        "generate start generation_id=%s brand_id=%s provider=%s preset=%s logo_mode=%s",
        generation_id, brand_id, request.provider.value,
        request.platform_preset.value, request.logo_mode.value,
    )

    provider_was_asked = False
    try:
        prompt, api_key, logo = await run_in_threadpool(
            _begin_run, checked, generation_id
        )
        provider_was_asked = True
        result = await _ask_provider(request, generation_id, prompt, api_key)
        row = await run_in_threadpool(
            _store_result, checked, generation_id, result, logo
        )
        logger.info(
            "generate success generation_id=%s brand_id=%s",
            generation_id, brand_id,
        )
        return build_response(row, brand["name"])

    except (LogoRequiredError, LogoUnreadableError) as e:
        await run_in_threadpool(_mark_failed, generation_id, e.code, e.message)
        logger.info(
            "generate failed code=%s generation_id=%s brand_id=%s",
            e.code, generation_id, brand_id,
        )
        raise
    except ServiceError as e:
        logger.info(
            "generate outcome dropped code=%s generation_id=%s brand_id=%s",
            e.code, generation_id, brand_id,
        )
        raise
    except ProviderError as e:
        await run_in_threadpool(_mark_failed, generation_id, e.code, e.user_message)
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
        crash = GenerationCrashedError(provider_was_asked)
        try:
            await run_in_threadpool(
                _mark_failed,
                generation_id,
                crash.code,
                crash.message if provider_was_asked else "Internal error",
            )
        finally:
            # It may have been stored before things broke.
            await run_in_threadpool(
                _discard_unused_image,
                generation_id,
                generation_image_path(brand_id, generation_id),
            )
        raise crash from e


def _begin_run(
    checked: CheckedGeneration, generation_id: UUID
) -> tuple[str, str, Image.Image | None]:
    """Mark the Generation as processing and gather what the run needs.

    Returns the full prompt, the Provider Key and the logo to stamp on, if any.
    """
    # Checked before the Provider is called, so that nobody pays for nothing.
    if _update_unfinished(generation_id, {"status": "processing"}) is None:
        raise _ended_early(generation_id)

    request = checked.request
    preset = request.platform_preset.value
    width, height, _label = PLATFORM_PRESETS[preset]
    prompt = compose_full_prompt(
        user_prompt=request.prompt,
        brand_context=checked.brand_context,
        platform=build_platform_context(
            preset_id=preset,
            width=width,
            height=height,
            aspect_ratio=PRESET_TO_ASPECT_RATIO[preset],
        ),
        logo_mode=request.logo_mode.value,
        brand_has_logo=bool(checked.brand.get("logo_path")),
    )

    api_key = read_secret(checked.active_key["vault_secret_id"])
    if not api_key:
        raise ProviderError("INVALID_KEY", ERROR_USER_MESSAGES["INVALID_KEY"])
    # Also before the Provider is called: without its logo, a paid image is wasted.
    logo = _load_logo(checked.brand) if _needs_stamp(request.logo_mode) else None
    return prompt, api_key, logo


def _load_logo(brand: dict) -> Image.Image:
    bucket = get_service_client().storage.from_(settings.STORAGE_BUCKET)
    try:
        content = bucket.download(brand["logo_path"])
    except StorageException as exc:
        if is_missing_file_error(exc):
            raise LogoRequiredError from exc
        raise
    try:
        return read_logo(content)
    except Exception as exc:  # Pillow raises many kinds for a broken file
        raise LogoUnreadableError from exc


async def _ask_provider(
    request: GenerateRequest, generation_id: UUID, prompt: str, api_key: str
) -> ProviderResult:
    """Get the image from the Provider, or raise a ProviderError."""
    preset = request.platform_preset.value
    width, height, _label = PLATFORM_PRESETS[preset]
    model = MODEL_FOR_PROVIDER[request.provider.value]
    try:
        if request.provider is ProviderEnum.openai:
            return await asyncio.wait_for(
                openai_generate(
                    api_key=api_key,
                    prompt=prompt,
                    width=width,
                    height=height,
                    model=model,
                ),
                timeout=120.0,
            )
        return await asyncio.wait_for(
            asyncio.to_thread(
                gemini_generate,
                api_key=api_key,
                prompt=prompt,
                aspect_ratio=PRESET_TO_ASPECT_RATIO[preset],
                model=model,
            ),
            timeout=120.0,
        )
    except asyncio.TimeoutError as exc:
        raise ProviderError("TIMEOUT", ERROR_USER_MESSAGES["TIMEOUT"]) from exc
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


def _store_result(
    checked: CheckedGeneration,
    generation_id: UUID,
    result: ProviderResult,
    logo: Image.Image | None,
) -> dict:
    """Finish the image, store it, and return the succeeded Generation's row."""
    request = checked.request
    client = get_service_client()
    bucket = client.storage.from_(settings.STORAGE_BUCKET)
    width, height, _label = PLATFORM_PRESETS[request.platform_preset.value]

    image_bytes = resize_to_preset(result.image_bytes, width, height)
    if logo is not None:
        image_bytes = apply_watermark(image_bytes, logo)

    image_path = generation_image_path(checked.brand["id"], generation_id)
    bucket.upload(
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
    return row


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
    if status is not None and status not in FINISHED_STATUSES:
        raise InvalidHistoryQueryError(f"Invalid status filter: {status}")

    fail_lost_generations(user_id)
    query = (
        get_service_client()
        .table("generations")
        .select(_ROW_WITH_AGENT)
        .eq("brand_id", str(brand_id))
        .in_("status", FINISHED_STATUSES)
    )
    if provider:
        query = query.eq("provider", provider)
    if status:
        query = query.eq("status", status)
    rows, next_cursor = _fetch_page(query, cursor)

    logger.info(
        "history list brand_id=%s provider=%s status=%s cursor=%s returned=%d has_next=%s",
        brand_id, provider, status, bool(cursor), len(rows), next_cursor is not None,
    )

    return GenerationHistoryPage(
        items=[
            GenerationHistoryItem(**_list_item_fields(row), **_source_fields(row))
            for row in rows
        ],
        next_cursor=next_cursor,
        page_size=HISTORY_PAGE_SIZE,
    )


def list_all_generations(
    brand_id: UUID, user_id: str, cursor: str | None = None
) -> tuple[list[GenerationListItem], str | None]:
    """Return one page of the Brand's Generations, unfinished ones too, newest first.

    The second value is the cursor of the next page, or None on the last one.
    """
    get_owned_brand(brand_id, user_id)
    fail_lost_generations(user_id)
    query = (
        get_service_client()
        .table("generations")
        .select("*")
        .eq("brand_id", str(brand_id))
    )
    rows, next_cursor = _fetch_page(query, cursor)
    items = [GenerationListItem(**_list_item_fields(row)) for row in rows]
    return items, next_cursor


def get_generation(
    brand_id: UUID, user_id: str, generation_id: UUID
) -> GenerationResponse:
    """Return the Generation, finished or not."""
    brand = get_owned_brand(brand_id, user_id)
    fail_lost_generations(user_id)
    return build_response(find_generation(brand_id, generation_id), brand["name"])


def load_preview(brand_id: UUID, generation_id: UUID) -> bytes | None:
    """Return a small JPEG of a succeeded Generation's image, or None if that fails.

    Doesn't check who owns the Brand: call ``get_generation`` first.
    """
    try:
        image = (
            get_service_client()
            .storage.from_(settings.STORAGE_BUCKET)
            .download(generation_image_path(brand_id, generation_id))
        )
        return make_preview(image)
    except Exception:
        # The preview is an extra: the Generation and its link are still good.
        logger.exception("Failed to make a preview generation_id=%s", generation_id)
        return None


def get_finished_generation(
    brand_id: UUID, user_id: str, generation_id: UUID
) -> GenerationDetailResponse:
    brand = get_owned_brand(brand_id, user_id)
    fail_lost_generations(user_id)
    row = find_generation(brand_id, generation_id)

    # History exposes only terminal generations. A non-terminal row (pending/
    # processing, so still under way) would fail
    # GenerationDetailResponse's status enum, so treat it as not-found here.
    if row["status"] not in FINISHED_STATUSES:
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
        .select(_ROW_WITH_AGENT)
        .eq("id", str(generation_id))
        .eq("brand_id", str(brand_id))
        .maybe_single()
        .execute()
    )
    if result is None or result.data is None:
        raise GenerationNotFoundError
    return result.data


def iter_generations_of_brand(brand_id: UUID) -> Iterator[dict]:
    """Yield the id, status and image_path of every Generation, however many.

    Doesn't check who owns the Brand: call ``get_owned_brand`` first.
    """
    last_id = "00000000-0000-0000-0000-000000000000"
    # Until a page is empty, not just short: the server may return fewer rows than asked.
    while rows := (
        get_service_client()
        .table("generations")
        .select("id, status, image_path")
        .eq("brand_id", str(brand_id))
        .gt("id", last_id)
        .order("id")
        .limit(1000)
        .execute()
        .data
    ):
        yield from rows
        last_id = rows[-1]["id"]


def generation_image_path(brand_id: UUID | str, generation_id: UUID | str) -> str:
    """Where the Generation's image is stored, if it gets one."""
    return f"brands/{brand_id}/generations/{generation_id}.png"


def _fetch_page(query, cursor: str | None) -> tuple[list[dict], str | None]:
    """Run a query on Generations for one page, newest first, and the next cursor."""
    if cursor:
        cursor_created_at, cursor_id = _decode_cursor(cursor)
        query = query.or_(
            f"created_at.lt.{cursor_created_at},"
            f"and(created_at.eq.{cursor_created_at},id.lt.{cursor_id})"
        )
    rows = (
        query.order("created_at", desc=True)
        .order("id", desc=True)
        .limit(HISTORY_PAGE_SIZE + 1)
        .execute()
        .data
        or []
    )
    if len(rows) <= HISTORY_PAGE_SIZE:
        return rows, None
    rows = rows[:HISTORY_PAGE_SIZE]
    return rows, _encode_cursor(rows[-1]["created_at"], rows[-1]["id"])


def _needs_stamp(logo_mode: LogoModeEnum) -> bool:
    return logo_mode in (LogoModeEnum.watermark, LogoModeEnum.both)


def _check_logo(brand: dict, logo_mode: LogoModeEnum) -> None:
    if _needs_stamp(logo_mode) and not brand.get("logo_path"):
        raise LogoRequiredError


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


def build_response(row: dict, brand_name: str) -> GenerationResponse:
    return GenerationResponse(**_response_fields(row, brand_name))


def _build_detail_response(row: dict, brand_name: str) -> GenerationDetailResponse:
    return GenerationDetailResponse(
        **_response_fields(row, brand_name),
        **_source_fields(row),
        provider_request_id=row.get("provider_request_id"),
    )


def _response_fields(row: dict, brand_name: str) -> dict:
    """What is shown of a single Generation, whoever asks."""
    image_url = _build_public_image_url(row.get("image_path"))
    return {
        "id": row["id"],
        "prompt": row["prompt"],
        "provider": row["provider"],
        "model": row["model"],
        "platform_preset": row["platform_preset"],
        "width": row["width"],
        "height": row["height"],
        "logo_mode": row["logo_mode"],
        "status": row["status"],
        "image_url": image_url,
        "download_filename": _derive_download_filename(image_url, row, brand_name),
        "error_code": row.get("error_code"),
        "error_message": row.get("error_message"),
        "created_at": row["created_at"],
        "completed_at": row.get("completed_at"),
    }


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


def _list_item_fields(row: dict) -> dict:
    """What a list shows of a Generation, for either kind of list."""
    return {
        "id": row["id"],
        "prompt_excerpt": _build_prompt_excerpt(row["prompt"]),
        "provider": row["provider"],
        "model": row["model"],
        "platform_preset": row["platform_preset"],
        "width": row["width"],
        "height": row["height"],
        "logo_mode": row["logo_mode"],
        "status": row["status"],
        "image_url": _build_public_image_url(row.get("image_path")),
        "error_message": (
            row.get("error_message") if row.get("status") == "failed" else None
        ),
        "created_at": row["created_at"],
        "completed_at": row.get("completed_at"),
    }


def _source_fields(row: dict) -> dict:
    """Where the Generation was requested. Needs a row read with its Agent Connection."""
    connection = row["agent_connections"]
    return {
        "source": row["source"],
        "agent_name": connection["name"] if connection else None,
    }
