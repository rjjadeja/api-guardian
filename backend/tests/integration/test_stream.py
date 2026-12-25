"""The live stream: delivery, reconnection, limits and its end."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from app.context import AppContext
from app.core.clock import FrozenClock
from app.core.problems import ProblemError
from app.core.redis import stream_key
from app.stream.hub import MAX_PER_USER, QUEUE_SIZE, StreamHub
from app.stream.publisher import StreamPublisher

from ..contract import validate
from .conftest import START, Account, Api, Service, batch, event
from .helpers import auth_burst, evaluate

SOON = START + timedelta(minutes=15)


@pytest.fixture
async def hub(ctx: AppContext) -> AsyncIterator[StreamHub]:
    value = StreamHub(ctx.redis, ctx.clock, ping_seconds=0.2)
    yield value
    await value.close()


def parse(text: str) -> list[dict[str, Any]]:
    """Messages of an event stream, without comments and the retry line."""
    result = []
    for block in text.split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.split("\n") if ": " in line and line[0] != ":")
        if "event" in fields:
            result.append({**fields, "data": json.loads(fields["data"])})
    return result


async def send(ctx: AppContext, service: Service, *names: str) -> list[str]:
    key = stream_key(str(service.id))
    return [str(await ctx.redis.xadd(key, {"event": "metrics", "data": f'"{name}"'})) for name in names]


async def take(messages: AsyncIterator[str], count: int) -> list[Any]:
    """The data of the next messages; pings are skipped."""
    found: list[Any] = []
    async with asyncio.timeout(10):
        while len(found) < count:
            found += [message["data"] for message in parse(await anext(messages))]
    return found


async def test_the_worker_reaches_the_dashboard(
    api: Api, owner: Account, service: Service, ctx: AppContext
) -> None:
    before = str(await ctx.redis.xadd(stream_key(str(service.id)), {"event": "status", "data": "{}"}))
    await auth_burst(api, service)
    await evaluate(ctx)
    await StreamPublisher(ctx).metrics(service.id)
    api.app.state.stream_hub.shut_down()  # so that the response has an end
    response = await api.client.get(
        f"/api/v1/services/{service.id}/stream", headers={**owner.headers, "Last-Event-ID": before}
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-store"
    assert response.text.startswith("retry: 3000\n\n")
    messages = parse(response.text)
    found = {message["event"]: message["data"] for message in reversed(messages)}  # the first of each kind
    assert found["detection"]["action"] == "created"
    assert found["detection"]["detection"]["type"] == "AUTH_FAILURE_BURST"
    assert found["incident"]["action"] == "opened"
    assert found["metrics"]["request_count"] == found["metrics"]["count_4xx"] == 60
    for name, data in found.items():
        validate({"$ref": f"#/components/schemas/Stream{name.capitalize()}"}, data)
    assert messages[-1]["event"] == "bye"
    assert messages[-1]["data"] == {"reason": "shutdown"}


async def test_other_workspaces_have_no_access(api: Api, service: Service) -> None:
    stranger = await api.signup()
    assert (await stranger.get(f"/services/{service.id}/stream")).status_code == 404


async def test_live_messages_reach_every_viewer_once(
    ctx: AppContext, hub: StreamHub, service: Service
) -> None:
    await send(ctx, service, "old")
    first, second = [hub.messages(await hub.subscribe(service.id, uuid4(), None), SOON) for _ in range(2)]
    await send(ctx, service, "a", "b")
    assert await take(first, 2) == ["a", "b"]
    assert await take(second, 2) == ["a", "b"]
    await send(ctx, service, "c")
    assert await take(first, 1) == ["c"]
    await first.aclose()  # type: ignore[attr-defined]
    await second.aclose()  # type: ignore[attr-defined]


async def test_reconnect_continues_after_the_last_message(
    ctx: AppContext, hub: StreamHub, service: Service
) -> None:
    ids = await send(ctx, service, "a", "b", "c")
    messages = hub.messages(await hub.subscribe(service.id, uuid4(), ids[0]), SOON)
    await send(ctx, service, "d")
    assert await take(messages, 3) == ["b", "c", "d"]


async def test_reconnect_after_too_long(ctx: AppContext, hub: StreamHub, service: Service) -> None:
    empty = await hub.subscribe(service.id, uuid4(), "5-0")
    await send(ctx, service, "a")
    late = await hub.subscribe(service.id, uuid4(), "5-0")
    for subscriber in (empty, late):
        assert parse((await subscriber.queue.get()).encode())[0]["data"] == {"reason": "replay_unavailable"}


async def test_slow_viewer_is_told_to_reload(ctx: AppContext, hub: StreamHub, service: Service) -> None:
    ids = await send(ctx, service, *(str(n) for n in range(QUEUE_SIZE + 2)))
    messages = hub.messages(await hub.subscribe(service.id, uuid4(), ids[0]), SOON)
    assert await take(messages, 1) == [{"reason": "slow_consumer"}]


async def test_token_expires(clock: FrozenClock, hub: StreamHub, service: Service) -> None:
    messages = hub.messages(await hub.subscribe(service.id, uuid4(), None), SOON)
    assert await anext(messages) == "retry: 3000\n\n"
    assert await anext(messages) == ": ping\n\n"
    clock.advance(timedelta(minutes=16))
    assert await take(messages, 1) == [{"reason": "token_expired"}]
    assert [text async for text in messages] == []


async def test_connections_per_person(api: Api, owner: Account, service: Service) -> None:
    hub: StreamHub = api.app.state.stream_hub
    open_streams = [await hub.subscribe(service.id, owner.user_id, None) for _ in range(MAX_PER_USER)]
    refused = await owner.get(f"/services/{service.id}/stream")
    assert refused.status_code == 429
    assert int(refused.headers["retry-after"]) > 0
    hub.unsubscribe(open_streams[0])
    await hub.subscribe(service.id, owner.user_id, None)


async def test_redis_is_away(
    ctx: AppContext, hub: StreamHub, service: Service, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fail(*_: Any, **__: Any) -> None:
        raise RedisConnectionError

    monkeypatch.setattr(ctx.redis, "xrevrange", fail)
    with pytest.raises(ProblemError) as caught:
        await hub.subscribe(service.id, uuid4(), None)
    assert caught.value.code == "queue-unavailable"
    # The worker carries on without the stream.
    monkeypatch.setattr(ctx.redis, "pipeline", lambda **_: _broken())
    await StreamPublisher(ctx).metrics(service.id)


def _broken() -> Any:
    raise RedisConnectionError


async def test_no_message_without_traffic(api: Api, ctx: AppContext, service: Service) -> None:
    await StreamPublisher(ctx).metrics(service.id)
    assert await ctx.redis.exists(stream_key(str(service.id))) == 0
    await api.ingest(service, batch([event(START)]))
    await evaluate(ctx)
    await StreamPublisher(ctx).metrics(service.id)
    assert await ctx.redis.xlen(stream_key(str(service.id))) >= 1
