from __future__ import annotations

from typing import Literal
from uuid import UUID

from fastapi import APIRouter

from app.auth.dependencies import CurrentUser
from app.context import Context
from app.core.pagination import Paging
from app.recommendations import service
from app.recommendations.schemas import RecommendationPage

router = APIRouter(prefix="/services", tags=["recommendations"])


@router.get("/{service_id}/recommendations", operation_id="listRecommendations")
async def list_recommendations(
    ctx: Context,
    principal: CurrentUser,
    service_id: UUID,
    paging: Paging,
    subject_kind: Literal["ENDPOINT", "CLIENT"] | None = None,
) -> RecommendationPage:
    return await service.list_recommendations(ctx, principal, service_id, subject_kind, paging)
