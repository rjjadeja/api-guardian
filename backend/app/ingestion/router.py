from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Header, Request

from app.context import Context
from app.ingestion import service
from app.ingestion.schemas import BatchIn, IngestResult

router = APIRouter(tags=["ingestion"])

# The body is read by hand, because it may be compressed and has a size limit.
REQUEST_BODY: dict[str, Any] = {
    "requestBody": {
        "required": True,
        "content": {"application/json": {"schema": BatchIn.model_json_schema()}},
    }
}


@router.post("/ingest", status_code=202, operation_id="ingestBatch", openapi_extra=REQUEST_BODY)
async def ingest(
    ctx: Context, request: Request, x_ingest_key: Annotated[str | None, Header()] = None
) -> IngestResult:
    return await service.ingest(ctx, request.app.state.publisher, request, x_ingest_key)
