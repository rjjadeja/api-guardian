from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Request
from fastapi.responses import StreamingResponse

from app.auth.dependencies import CurrentUser
from app.context import Context
from app.services.service import require_service
from app.stream.hub import StreamHub

router = APIRouter(prefix="/services", tags=["metrics"])


@router.get("/{service_id}/stream", operation_id="streamService", response_class=StreamingResponse)
async def stream(
    ctx: Context,
    request: Request,
    principal: CurrentUser,
    service_id: UUID,
    last_event_id: Annotated[str | None, Header(pattern=r"^[0-9]{1,18}-[0-9]{1,18}$")] = None,
) -> StreamingResponse:
    async with ctx.db.begin() as conn:
        await require_service(conn, principal.tenant_id, service_id)
    hub: StreamHub = request.app.state.stream_hub
    subscriber = await hub.subscribe(service_id, principal.user_id, last_event_id)
    return StreamingResponse(
        hub.messages(subscriber, principal.token_expires_at),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
