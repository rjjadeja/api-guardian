"""Reports with a stand-in for the language model, and without any model."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable
from datetime import timedelta
from typing import Any

import pytest

from app.ai.client import ModelClient
from app.ai.gemini import GeminiProvider
from app.context import AppContext
from app.recommendations.explain import explanations

from ..stub_model import StubModel, gemini, stub_model
from .conftest import Account, Api, Rows, Service, make_settings, running_api
from .helpers import auth_burst, evaluate

LIMIT = {
    "subject_kind": "ENDPOINT", "confidence": "HIGH", "limit_per_minute": 70, "burst": 18,
    "p50_per_minute": 11.0, "p995_per_minute": 42.0, "max_per_minute": 95.0, "headroom": 1.5,
    "client_minutes": 6000, "distinct_clients": 9, "days_covered": 14, "affected_client_minutes": 3,
}  # fmt: skip


def good(body: dict[str, Any]) -> tuple[int, Any]:
    """A usable report that names the client by its alias."""
    assert "client A" in body["input"]
    statement = {"text": "Client A failed to sign in 60 times.", "evidence_ids": ["E1"]}
    report = {
        "summary": "Client A sent many failed sign ins, flagged for review.",
        "what_happened": [statement],
        "evidence_shows": [statement],
        "likely_causes": [
            {"rank": 1, "cause": "An expired credential of client A", "reasoning": "All 60 requests failed.",
             "confidence": "MEDIUM", "evidence_ids": ["E1"]}
        ],
        "next_checks": ["Ask the owner of client A."],
    }  # fmt: skip
    return 200, gemini(json.dumps(report))


def edited(change: Callable[[dict[str, Any]], None]) -> Callable[[dict[str, Any]], tuple[int, Any]]:
    def answer(body: dict[str, Any]) -> tuple[int, Any]:
        report = json.loads(good(body)[1]["steps"][-1]["content"][0]["text"])
        change(report)
        return 200, gemini(json.dumps(report))

    return answer


@pytest.fixture
async def incident(api: Api, owner: Account, service: Service) -> str:
    await auth_burst(api, service, client="acme-production")
    await evaluate(api.ctx)
    return str((await owner.get("/incidents")).json()["items"][0]["id"])


@pytest.fixture
async def model(api: Api) -> AsyncIterator[StubModel]:
    with stub_model(good) as stub:
        api.app.state.model_client = ModelClient(api.ctx, GeminiProvider("k", None, stub.url))
        yield stub


async def report(owner: Account, incident_id: str, **body: Any) -> dict[str, Any]:
    response = await owner.post(f"/incidents/{incident_id}/report", body)
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


async def test_without_a_model(owner: Account, incident: str) -> None:
    result = await report(owner, incident)
    assert (result["source"], result["fallback_reason"], result["provider"]) == (
        "TEMPLATE",
        "NOT_CONFIGURED",
        None,
    )
    assert "client acme-production" in result["content"]["summary"]
    stored = (await owner.get(f"/incidents/{incident}")).json()
    assert stored["has_report"]
    assert stored["report"]["id"] == result["id"]


async def test_model_answer_with_real_names(
    owner: Account, incident: str, model: StubModel, rows: Rows
) -> None:
    result = await report(owner, incident)
    assert (result["source"], result["provider"]) == ("LLM", "gemini")
    assert "Client acme-production" in result["content"]["summary"]
    assert "acme-production" not in str(model.requests), "names of clients stay here"
    attempts = await rows("SELECT * FROM ai_requests")
    assert [(a["success"], a["attempt"], a["input_tokens"]) for a in attempts] == [(True, 1, 120)]

    assert (await report(owner, incident))["id"] == result["id"], "nothing changed, so nothing is generated"
    assert len(model.requests) == 1
    assert (await report(owner, incident, regenerate=True))["source"] == "LLM"
    assert len(model.requests) == 2


@pytest.mark.parametrize(
    ("answer", "reason", "calls", "code"),
    [
        (lambda _: (503, {}), "PROVIDER_ERROR", 2, "http_503"),
        (lambda _: (400, {}), "PROVIDER_ERROR", 1, "http_400"),
        (lambda _: (200, gemini("Sorry, no.")), "INVALID_OUTPUT", 2, "not_json"),
        (lambda _: (200, gemini("{}")), "INVALID_OUTPUT", 2, "schema"),
        (edited(lambda r: r.update(summary="Failures rose by 73 percent.")), "INVALID_OUTPUT", 2, "numbers"),
        (edited(lambda r: r.update(summary="A malicious attack.")), "INVALID_OUTPUT", 2, "wording"),
        (
            edited(lambda r: r["what_happened"][0].update(evidence_ids=["E7"])),
            "INVALID_OUTPUT",
            2,
            "evidence_ids",
        ),
    ],
)
async def test_unusable_answers_give_the_template(
    owner: Account,
    incident: str,
    model: StubModel,
    rows: Rows,
    answer: Callable[[dict[str, Any]], tuple[int, Any]],
    reason: str,
    calls: int,
    code: str,
) -> None:
    model.answer = answer
    result = await report(owner, incident)
    assert (result["source"], result["fallback_reason"]) == ("TEMPLATE", reason)
    assert len(model.requests) == calls
    assert {row["error_code"] for row in await rows("SELECT error_code FROM ai_requests")} == {code}
    model.answer = good
    assert (await report(owner, incident))["source"] == "LLM", "a fallback is not kept"


async def test_slow_model(
    owner: Account, incident: str, model: StubModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.ai.client.TIMEOUT_SECONDS", 0.1)
    model.delay = 0.5
    assert (await report(owner, incident))["fallback_reason"] == "TIMEOUT"


async def test_quota(database_url: str, ctx: AppContext) -> None:
    limited = AppContext.create(make_settings(database_url, ai_requests_per_minute=1), ctx.clock)
    async with running_api(limited) as api:
        with stub_model(good) as stub:
            api.app.state.model_client = ModelClient(limited, GeminiProvider("k", None, stub.url))
            owner = await api.signup()
            service = await api.service(owner)
            await auth_burst(api, service)
            await evaluate(limited)
            incident_id = (await owner.get("/incidents")).json()["items"][0]["id"]
            assert (await report(owner, incident_id))["source"] == "LLM"
            again = await report(owner, incident_id, regenerate=True)
            assert again["fallback_reason"] == "RATE_LIMITED"
    await limited.close()


async def test_report_becomes_outdated(api: Api, owner: Account, service: Service, incident: str) -> None:
    await report(owner, incident)
    assert (await owner.get(f"/incidents/{incident}")).json()["report"]["outdated"] is False
    await auth_burst(api, service, client="second", at=api.ctx.clock.now().replace(second=0))
    api.ctx.clock.advance(timedelta(minutes=2))  # type: ignore[attr-defined]
    await evaluate(api.ctx)
    assert (await owner.get(f"/incidents/{incident}")).json()["report"]["outdated"] is True


async def test_explanations_of_limits(ctx: AppContext, owner: Account) -> None:
    item = LIMIT
    texts = {
        "R0": "A limit of 70 a minute leaves room above the usual 42.",
        "R1": "It would block 80 percent.",
        "R2": "The limit_per_minute is 70.",
    }

    def answer(_: dict[str, Any]) -> tuple[int, Any]:
        items = [{"id": key, "explanation": text} for key, text in texts.items()]
        return 200, gemini(json.dumps({"items": items}))

    with stub_model(answer) as stub:
        client = ModelClient(ctx, GeminiProvider("k", None, stub.url))
        assert await explanations(client, owner.tenant_id, [item, item, item]) == {0: texts["R0"]}
        texts["R0"] = texts["R1"]
        assert await explanations(client, owner.tenant_id, [{**item, "burst": 19}]) == {}
    assert await explanations(ModelClient(ctx, None), owner.tenant_id, [item]) == {}


async def test_many_limits_are_explained_in_several_calls(ctx: AppContext, owner: Account) -> None:
    def answer(body: dict[str, Any]) -> tuple[int, Any]:
        data = json.loads(body["input"].split("\n", 1)[1])
        items = [{"id": item["id"], "explanation": "Room above the usual 42."} for item in data]
        # The second answer was cut off.
        text = json.dumps({"items": items})
        return 200, gemini(text[:40] if data[0]["id"] == "R10" else text)

    with stub_model(answer) as stub:
        client = ModelClient(ctx, GeminiProvider("k", None, stub.url))
        texts = await explanations(client, owner.tenant_id, [LIMIT] * 23)
    assert sorted(texts) == [*range(10), 20, 21, 22]
    assert len(stub.requests) == 4
