"""Reading a request body with a limit before and after decompression."""

from __future__ import annotations

import json
import zlib
from typing import Any

from starlette.requests import Request

from app.core.problems import ProblemError

MAX_BODY_BYTES = 512 * 1024


def _too_large() -> ProblemError:
    return ProblemError("payload-too-large", "The body must not exceed 512 KB, also after decompression.")


async def read_body(request: Request) -> bytes:
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        raise _too_large()
    encoding = request.headers.get("content-encoding", "identity").strip().lower()
    if encoding not in {"identity", "gzip"}:
        raise ProblemError("unsupported-media-type", "Only gzip is accepted as content encoding.")
    media_type = request.headers.get("content-type", "application/json").partition(";")[0].strip().lower()
    if media_type != "application/json":
        raise ProblemError("unsupported-media-type", "The content type must be application/json.")

    received = 0
    body = bytearray()
    decompressor = zlib.decompressobj(wbits=16 + zlib.MAX_WBITS) if encoding == "gzip" else None
    async for chunk in request.stream():
        received += len(chunk)
        if received > MAX_BODY_BYTES:
            raise _too_large()
        if decompressor is None:
            body += chunk
            continue
        try:
            body += decompressor.decompress(chunk, MAX_BODY_BYTES + 1 - len(body))
        except zlib.error:
            raise ProblemError("malformed-json", "The body is not valid gzip data.") from None
        if len(body) > MAX_BODY_BYTES:
            raise _too_large()
    if decompressor is not None and not decompressor.eof:
        raise ProblemError("malformed-json", "The gzip data is incomplete.")
    return bytes(body)


def parse_json(body: bytes) -> Any:
    try:
        return json.loads(body)
    except (ValueError, RecursionError):
        raise ProblemError("malformed-json", "The body is not valid JSON.") from None
