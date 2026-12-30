import logging
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from storage3.exceptions import StorageException

from app.config import settings
from app.core.auth import User, get_current_user
from app.core.supabase import get_service_client
from app.models.generation import (
    GenerateRequest,
    GenerationDetailResponse,
    GenerationHistoryPage,
    GenerationResponse,
)
from app.services import generations
from app.services.brands import get_owned_brand

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/brands/{brand_id}", tags=["generations"])


def _error_response(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status_code,
        detail={
            "error": {
                "code": code,
                "message": message,
                "request_id": str(uuid4()),
            }
        },
    )


def _is_already_missing_storage_error(exc: Exception) -> bool:
    status_code = str(getattr(exc, "status", ""))
    error_code = str(getattr(exc, "code", "")).lower()
    message = str(getattr(exc, "message", str(exc))).lower()
    return (
        status_code == "404"
        or error_code in {"not_found", "notfound", "object_not_found", "objectnotfound"}
        or "not found" in message
        or "does not exist" in message
    )


@router.post("/generate", response_model=GenerationResponse)
async def generate_image(
    brand_id: UUID,
    body: GenerateRequest,
    current_user: User = Depends(get_current_user),
) -> GenerationResponse:
    checked = generations.check_generation(brand_id, current_user.id, body)
    generation_id = generations.create_generation(checked)
    return await generations.run_generation(checked, generation_id)


@router.get("/generations", response_model=GenerationHistoryPage)
async def list_generation_history(
    brand_id: UUID,
    current_user: User = Depends(get_current_user),
    provider: str | None = Query(None),
    status: str | None = Query(None),
    cursor: str | None = Query(None),
) -> GenerationHistoryPage:
    return generations.list_generations(
        brand_id, current_user.id, provider=provider, status=status, cursor=cursor
    )


@router.get("/generations/{generation_id}", response_model=GenerationDetailResponse)
async def get_generation_detail(
    brand_id: UUID,
    generation_id: UUID,
    current_user: User = Depends(get_current_user),
) -> GenerationDetailResponse:
    return generations.get_finished_generation(
        brand_id, current_user.id, generation_id
    )


@router.delete("/generations/{generation_id}", status_code=204)
async def delete_generation(
    brand_id: UUID,
    generation_id: UUID,
    current_user: User = Depends(get_current_user),
) -> None:
    get_owned_brand(brand_id, current_user.id)

    client = get_service_client()
    row = generations.find_generation(brand_id, generation_id)

    # A Generation still under way can store its image at any moment.
    unfinished = row["status"] in generations.UNFINISHED_STATUSES
    image_path = row.get("image_path")
    if image_path:
        try:
            client.storage.from_(settings.STORAGE_BUCKET).remove([image_path])
        except StorageException as exc:
            if _is_already_missing_storage_error(exc):
                pass
            else:
                logger.warning(
                    "storage delete failed brand_id=%s generation_id=%s path=%s error=%s",
                    brand_id, generation_id, image_path, exc,
                )
                raise _error_response(
                    502, "STORAGE_DELETE_FAILED",
                    "Failed to delete stored image. Please try again.",
                )

    # Storage is removed first (above) so a "deleted" image is never left publicly
    # reachable. If the DB delete fails after that, surface a clean retryable error:
    # the row briefly points at a now-missing object, and a retry heals it (the
    # storage remove tolerates an already-missing object via _is_already_missing_storage_error).
    try:
        client.table("generations").delete().eq("id", str(generation_id)).eq(
            "brand_id", str(brand_id)
        ).execute()
    except Exception as exc:
        logger.error(
            "db delete failed after storage removal brand_id=%s generation_id=%s path=%s error=%s",
            brand_id, generation_id, image_path, exc,
        )
        raise _error_response(
            502, "DELETE_FAILED",
            "Failed to delete the generation. Please try again.",
        )

    if unfinished:
        image_path = generations.generation_image_path(brand_id, generation_id)
        try:
            client.storage.from_(settings.STORAGE_BUCKET).remove([image_path])
        except Exception as exc:
            logger.warning(
                "late image delete failed brand_id=%s generation_id=%s path=%s error=%s",
                brand_id, generation_id, image_path, exc,
            )

    logger.info(
        "generation deleted brand_id=%s generation_id=%s",
        brand_id, generation_id,
    )
