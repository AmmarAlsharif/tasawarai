from uuid import UUID

from fastapi import APIRouter, Depends

from app.core.auth import User, get_current_user
from app.models.kit import KitResponse, UpsertKitRequest
from app.services import kits

router = APIRouter(prefix="/brands/{brand_id}/kit", tags=["brand-kit"])


@router.get("", response_model=KitResponse)
async def get_kit(brand_id: UUID, current_user: User = Depends(get_current_user)):
    return kits.get_kit(brand_id, current_user.id)


@router.put("", response_model=KitResponse)
async def upsert_kit(
    brand_id: UUID,
    body: UpsertKitRequest,
    current_user: User = Depends(get_current_user),
):
    return kits.save_kit(brand_id, current_user.id, body.answers)
