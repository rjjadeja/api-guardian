"""Evidence, templates, checks of generated text and the model providers."""

from __future__ import annotations

import copy
from datetime import timedelta
from typing import Any

import pytest

from app.ai.client import InvalidOutputError
from app.ai.evidence import MAX_ITEMS, Names, build_evidence
from app.ai.gemini import GeminiProvider
from app.ai.groq import GroqProvider
from app.ai.ollama import OllamaProvider
from app.ai.provider import Provider, ProviderError, create_provider
from app.ai.report import LIMITS, model_schema
from app.ai.schemas import ReportContent, ReportEvidence
from app.ai.templates import template_report
from app.ai.verify import check_report, report_texts
from app.core.settings import Settings
from app.detection.episodes import Detection
from app.detection.types import DetectionType, SubjectKind
from app.detection.wording import is_neutral
from app.incidents.timeline import TrafficChange, traffic_entry

from ..stub_model import gemini, stub_model
from .builders import END, detection

D = DetectionType


def label(endpoint_id: int) -> str:
    return f"GET /route-{endpoint_id}"


def by_client(type_: DetectionType, metric: str, key: str = "acme-7", **changes: Any) -> Detection:
    values = {
        "subject_kind": SubjectKind.CLIENT, "subject_key": key, "endpoint_id": None, "metric": metric,
        "unit": "count", "observed_value": 99, "expected_high": 15, "score": None,
    }  # fmt: skip
    return detection(type_, **{**values, **changes})


def outage() -> list[Detection]:
    slow = detection(D.LATENCY_DRIFT, metric="p95_5m", unit="ms", observed_value=912.4, expected_high=180.2,
                     onset_at=END - timedelta(minutes=9), ended_at=END)  # fmt: skip
    return [slow, detection(endpoint_id=2, subject_key="2")]


def evidence(detections: list[Detection], rose: bool = False) -> list[ReportEvidence]:
    change = TrafficChange(END, 900, 200) if rose else None
    return build_evidence(detections, traffic_entry(change, END - timedelta(minutes=9)), Names(label))


class TestEvidence:
    def test_items_are_numbered_and_limited(self) -> None:
        many = [by_client(D.AUTH_FAILURE_BURST, "auth_failures_5m", f"c{n}") for n in range(60)]
        items = evidence(many)
        assert len(items) == MAX_ITEMS
        assert [item.id for item in items[:2]] == ["E1", "E2"]

    def test_outage(self) -> None:
        kinds = [item.kind for item in evidence(outage())]
        assert kinds == ["TRAFFIC_CHANGE", "FIRST_DEGRADATION", "DEGRADATION", "RECOVERY"]

    def test_aliases_hide_clients_and_addresses(self) -> None:
        items = [
            by_client(D.DESTRUCTIVE_BURST, "deletes_5m", variant="delete"),
            by_client(D.CROSS_TENANT_ACCESS, "owners_15m", "other"),
            detection(D.AUTH_FAILURE_BURST, subject_kind=SubjectKind.IP, subject_key="203.0.113.9",
                      endpoint_id=None, metric="auth_failures_5m", unit="count"),
        ]  # fmt: skip
        names = Names(label, use_aliases=True)
        text = " ".join(item.model_dump_json() for item in build_evidence(items, None, names))
        assert "client A" in text
        assert "client B" in text
        assert "IP 1" in text
        assert not any(name in text for name in ("acme-7", "other", "203.0.113.9"))
        restored = names.restore("Client A and client B used IP 1, client C did not.")
        for name in ("acme-7", "other", "203.0.113.9", "client C"):
            assert name in restored


class TestTemplate:
    @pytest.mark.parametrize(
        ("detections", "rose", "cause"),
        [
            (outage(), False, "A dependency of GET /route-1 became slow"),
            ([detection()], False, "A recent change to GET /route-1"),
            ([detection()], True, "Load above the usual level"),
            ([by_client(D.AUTH_FAILURE_BURST, "auth_failures_5m")], False, "Repeated failed sign in"),
            ([by_client(D.DESTRUCTIVE_BURST, "deletes_5m")], False, "A bulk operation"),
            ([by_client(D.DESTRUCTIVE_BURST, "writes_5m")], False, "A bulk operation"),
            ([by_client(D.CROSS_TENANT_ACCESS, "owners_15m")], False, "Client acme-7 read many records"),
            ([by_client(D.ENUMERATION, "resources_5m", endpoint_id=1)], False, "Client acme-7 read many"),
            (
                [detection(D.UNAUTHENTICATED_SUCCESS, metric="unauth_success_15m", unit="count")],
                False,
                "An authentication check on GET /route-1",
            ),
            ([by_client(D.BEHAVIOURAL_OUTLIER, "outlier_score")], False, "The evidence does not point"),
        ],
    )
    def test_leading_cause(self, detections: list[Detection], rose: bool, cause: str) -> None:
        items = evidence(detections, rose)
        report = template_report(items)
        assert report.likely_causes[0].cause.startswith(cause)
        # The template has to pass the checks that apply to generated text.
        assert check_report(report.model_dump(), items) == report
        assert all(is_neutral(text) for text in report_texts(report))

    def test_earlier_traffic_is_not_blamed_when_it_was_over(self) -> None:
        busy = detection(D.TRAFFIC_SPIKE, metric="requests_5m", unit="count", observed_value=194,
                         endpoint_id=3, expected_high=23, onset_at=END - timedelta(minutes=20),
                         ended_at=END - timedelta(minutes=10))  # fmt: skip
        items = evidence([busy, *outage()])
        report = template_report(items)
        assert not [cause for cause in report.likely_causes if cause.cause.startswith("Load above")]
        assert f"starting at {END - timedelta(minutes=20):%H:%M} UTC" in report.summary
        times = [statement.text[:5] for statement in report.what_happened]
        assert times == sorted(times)

    def test_long_names_are_shortened(self) -> None:
        def long_label(endpoint_id: int) -> str:
            return "GET /" + "a" * 199

        items = build_evidence([detection(endpoint_id=n, subject_key=str(n)) for n in range(1, 6)], None,
                               Names(long_label))  # fmt: skip
        template_report(items)


class TestChecks:
    items = evidence(outage())

    def report(self) -> dict[str, Any]:
        return copy.deepcopy(template_report(self.items).model_dump())

    def reject(self, data: Any, code: str) -> None:
        with pytest.raises(InvalidOutputError, match=code):
            check_report(data, self.items)

    def test_schema(self) -> None:
        self.reject([], "schema")
        self.reject({**self.report(), "extra": 1}, "schema")
        self.reject({**self.report(), "summary": "x" * 601}, "schema")
        self.reject({**self.report(), "likely_causes": []}, "schema")

    def test_unknown_evidence(self) -> None:
        data = self.report()
        data["what_happened"][0]["evidence_ids"] = ["E99"]
        self.reject(data, "evidence_ids")

    def test_ranks_have_no_gaps(self) -> None:
        data = self.report()
        data["likely_causes"][0]["rank"] = 2
        self.reject(data, "ranks")

    @pytest.mark.parametrize(
        "text", ["It took 913 ms.", "Usage grew by 37 percent.", "1,234 requests failed."]
    )
    def test_invented_numbers(self, text: str) -> None:
        self.reject({**self.report(), "summary": text}, "numbers")

    @pytest.mark.parametrize(
        "text", ["It took 912.4 ms.", "About 912 ms, 2 endpoints.", "50 percent failed."]
    )
    def test_numbers_of_the_evidence(self, text: str) -> None:
        assert check_report({**self.report(), "summary": text}, self.items).summary == text

    def test_accusations(self) -> None:
        self.reject({**self.report(), "summary": "This was an attack."}, "wording")


def test_schema_for_the_model_has_no_references_and_limits() -> None:
    schema = model_schema()
    assert "$ref" not in str(schema)
    assert not any(f"'{limit}'" in str(schema) for limit in LIMITS)
    assert set(schema["properties"]) == set(ReportContent.model_fields)


SCHEMA = {"type": "object"}
ANSWERS = {
    "gemini": gemini('{"a": 1}'),
    "groq": {
        "choices": [{"message": {"content": '{"a": 1}'}}],
        "usage": {"prompt_tokens": 120, "completion_tokens": 40},
    },
    "ollama": {"message": {"content": '{"a": 1}'}, "prompt_eval_count": 120, "eval_count": 40},
}


def provider(name: str, url: str) -> Provider:
    if name == "gemini":
        return GeminiProvider("secret", None, url)
    return GroqProvider("secret", None, url) if name == "groq" else OllamaProvider(url)


@pytest.mark.parametrize("name", list(ANSWERS))
class TestProviders:
    async def test_answer(self, name: str) -> None:
        with stub_model(lambda _: (200, ANSWERS[name])) as stub:
            result = await provider(name, stub.url).generate_json("system", "prompt", SCHEMA, 5)
        assert (result.text, result.input_tokens, result.output_tokens) == ('{"a": 1}', 120, 40)
        body = str(stub.requests[0])
        assert "system" in body
        assert "prompt" in body
        assert ("secret" in str(stub.headers[0])) is (name != "ollama")

    @pytest.mark.parametrize(("status", "retryable"), [(503, True), (400, False), (429, False)])
    async def test_error_status(self, name: str, status: int, retryable: bool) -> None:
        with stub_model(lambda _: (status, {})) as stub, pytest.raises(ProviderError) as caught:
            await provider(name, stub.url).generate_json("s", "p", SCHEMA, 5)
        assert (caught.value.reason, caught.value.retryable) == ("PROVIDER_ERROR", retryable)
        assert caught.value.code == f"http_{status}"

    @pytest.mark.parametrize("content", [{}, [], b"no json", {"steps": [], "choices": [], "message": None}])
    async def test_unexpected_answer(self, name: str, content: Any) -> None:
        with stub_model(lambda _: (200, content)) as stub, pytest.raises(ProviderError) as caught:
            await provider(name, stub.url).generate_json("s", "p", SCHEMA, 5)
        assert caught.value.reason == "INVALID_OUTPUT"

    async def test_timeout(self, name: str) -> None:
        with stub_model(lambda _: (200, ANSWERS[name])) as stub, pytest.raises(ProviderError) as caught:
            stub.delay = 0.4
            await provider(name, stub.url).generate_json("s", "p", SCHEMA, 0.1)
        assert caught.value.reason == "TIMEOUT"

    async def test_unreachable(self, name: str) -> None:
        with pytest.raises(ProviderError) as caught:
            await provider(name, "http://127.0.0.1:9").generate_json("s", "p", SCHEMA, 5)
        assert caught.value.reason in {"PROVIDER_ERROR", "TIMEOUT"}


def settings(**values: Any) -> Settings:
    return Settings(
        database_url="x", redis_url="x", jwt_secret="x" * 32, app_encryption_key="x" * 32, **values
    )


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ({}, None),
        ({"llm_api_key": " "}, None),
        ({"llm_api_key": "k"}, "gemini"),
        ({"llm_api_key": "k", "llm_provider": "groq"}, "groq"),
        ({"llm_provider": "ollama"}, None),
        ({"llm_provider": "ollama", "ollama_base_url": "http://localhost:11434"}, "ollama"),
    ],
)
def test_choice_of_the_provider(values: dict[str, Any], expected: str | None) -> None:
    chosen = create_provider(settings(**values))
    assert (chosen.name if chosen else None) == expected


def test_demo_needs_a_password() -> None:
    with pytest.raises(ValueError, match="DEMO_PASSWORD"):
        settings(demo_mode=True, demo_password="")
