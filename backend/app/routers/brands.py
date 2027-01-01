import io
import logging
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from PIL import Image

from app.config import settings
from app.core.auth import User, get_current_user
from app.core.supabase import get_service_client
from app.core.vault import delete_secret
from app.models.brand import (
    BrandListItem,
    BrandResponse,
    CreateBrandRequest,
    DeleteBrandRequest,
    LogoUploadResponse,
    UpdateBrandRequest,
)
from app.services import brands
from app.services.generations import generation_image_path, iter_generations_of_brand

logger = logging.getLogger(__name__)

# Supabase Storage removes at most 1000 files per request.
_REMOVE_BATCH = 1000

router = APIRouter(prefix="/brands", tags=["brands"])


def _error_response(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status_code,
        detail={"error": {"code": code, "message": message, "request_id": str(uuid4())}},
    )


@router.post("", response_model=BrandResponse, status_code=status.HTTP_201_CREATED)
async def create_brand(
    body: CreateBrandRequest, current_user: User = Depends(get_current_user)
):
    return brands.create_brand(current_user.id, body.name)


@router.get("", response_model=list[BrandListItem])
async def list_brands(current_user: User = Depends(get_current_user)):
    return brands.list_brands(current_user.id)


@router.get("/{brand_id}", response_model=BrandResponse)
async def get_brand(brand_id: UUID, current_user: User = Depends(get_current_user)):
    return brands.get_brand(brand_id, current_user.id)


@router.patch("/{brand_id}", response_model=BrandResponse)
async def update_brand(
    brand_id: UUID,
    body: UpdateBrandRequest,
    current_user: User = Depends(get_current_user),
):
    return brands.rename_brand(brand_id, current_user.id, body.name)


@router.delete("/{brand_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_brand(
    brand_id: UUID,
    body: DeleteBrandRequest,
    current_user: User = Depends(get_current_user),
):
    brand = brands.get_owned_brand(brand_id, current_user.id)
    if body.confirm_name != brand["name"]:
        raise _error_response(
            400, "NAME_MISMATCH", "Confirmation name does not match brand name"
        )
    client = get_service_client()

    # Step 1: Delete generation images from storage
    generations = list(iter_generations_of_brand(brand_id))
    _remove_images([gen["image_path"] for gen in generations if gen["image_path"]])

    # Step 2: Delete brand logo from storage
    if brand.get("logo_path"):
        try:
            client.storage.from_(settings.STORAGE_BUCKET).remove([brand["logo_path"]])
        except Exception as e:
            logger.warning(f"Failed to delete logo {brand['logo_path']}: {e}")

    # Step 3: Delete Vault secrets for provider keys
    keys_result = (
        client.table("provider_keys")
        .select("vault_secret_id")
        .eq("brand_id", str(brand_id))
        .execute()
    )
    for key in keys_result.data or []:
        try:
            delete_secret(key["vault_secret_id"])
        except Exception as e:
            logger.warning(f"Failed to delete vault secret: {e}")

    # Step 4: Delete the brand row (DB cascade handles related tables)
    client.table("brands").delete().eq("id", str(brand_id)).execute()

    # Step 5: Remove images stored by generations that finished during the steps above,
    # or left behind by failed ones whose run was cut short
    _remove_images(
        [
            generation_image_path(brand_id, gen["id"])
            for gen in generations
            if gen["status"] != "succeeded"
        ]
    )


def _remove_images(paths: list[str]) -> None:
    """Remove the files from storage, logging the ones that can't be."""
    bucket = get_service_client().storage.from_(settings.STORAGE_BUCKET)
    for start in range(0, len(paths), _REMOVE_BATCH):
        batch = paths[start : start + _REMOVE_BATCH]
        try:
            bucket.remove(batch)
        except Exception as e:
            logger.warning(f"Failed to delete generation images {batch}: {e}")


@router.post("/{brand_id}/logo", response_model=LogoUploadResponse)
async def upload_logo(
    brand_id: UUID,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
):
    brand = brands.get_owned_brand(brand_id, current_user.id)

    file_bytes = await file.read()
    if len(file_bytes) > 5 * 1024 * 1024:
        raise _error_response(400, "VALIDATION_ERROR", "File size exceeds 5 MB limit")

    try:
        img = Image.open(io.BytesIO(file_bytes))
        img.thumbnail((512, 512))
    except Exception as e:
        logger.warning(f"Image processing failed: {e}")
        raise _error_response(400, "VALIDATION_ERROR", "Invalid or corrupted image file") from e

    # Validate actual image format (don't trust client content_type)
    allowed_formats = {"PNG": ("png", "image/png"), "JPEG": ("jpg", "image/jpeg"), "WEBP": ("webp", "image/webp")}
    if img.format not in allowed_formats:
        raise _error_response(
            400, "INVALID_FILE_TYPE", "Only PNG, JPG, and WebP images are accepted"
        )
    ext, mime_type = allowed_formats[img.format]

    output = io.BytesIO()
    img.save(output, format=img.format)
    resized_bytes = output.getvalue()

    storage_path = f"brands/{brand_id}/logo.{ext}"

    client = get_service_client()
    old_logo_path = brand.get("logo_path")

    client.storage.from_(settings.STORAGE_BUCKET).upload(
        storage_path, resized_bytes, {"content-type": mime_type, "upsert": "true"}
    )

    try:
        update_result = client.table("brands").update({"logo_path": storage_path}).eq(
            "id", str(brand_id)
        ).execute()
    except Exception:
        if old_logo_path != storage_path:
            try:
                client.storage.from_(settings.STORAGE_BUCKET).remove([storage_path])
            except Exception as cleanup_err:
                logger.warning(f"Failed to clean up uploaded logo after DB error: {cleanup_err}")
        raise

    if old_logo_path and old_logo_path != storage_path:
        try:
            client.storage.from_(settings.STORAGE_BUCKET).remove([old_logo_path])
        except Exception as e:
            logger.warning(f"Failed to delete old logo {old_logo_path}: {e}")

    if not update_result.data:
        try:
            client.storage.from_(settings.STORAGE_BUCKET).remove([storage_path])
        except Exception as cleanup_err:
            logger.warning(
                f"Failed to clean up uploaded logo after missing brand update: {cleanup_err}"
            )
        raise _error_response(404, "BRAND_NOT_FOUND", "Brand not found")

    updated_row = update_result.data[0]
    return LogoUploadResponse(
        logo_url=brands.build_logo_url(storage_path, updated_row.get("updated_at"))
    )


@router.delete("/{brand_id}/logo", status_code=status.HTTP_204_NO_CONTENT)
async def delete_logo(brand_id: UUID, current_user: User = Depends(get_current_user)):
    brand = brands.get_owned_brand(brand_id, current_user.id)
    if not brand.get("logo_path"):
        raise _error_response(404, "LOGO_NOT_FOUND", "Brand has no logo to delete")

    client = get_service_client()
    try:
        client.storage.from_(settings.STORAGE_BUCKET).remove([brand["logo_path"]])
    except Exception as e:
        logger.warning(f"Failed to delete logo from storage: {e}")
    client.table("brands").update({"logo_path": None}).eq(
        "id", str(brand_id)
    ).execute()
