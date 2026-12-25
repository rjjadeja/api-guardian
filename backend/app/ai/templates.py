"""Report without a language model, written from the same evidence."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from app.ai.schemas import LikelyCause, ReportContent, ReportEvidence, ReportStatement
from app.detection.wording import REVIEW

_BY_METRIC = {
    "auth_failures_5m": (
        "Repeated failed sign in attempts by {subject}, or an expired credential in an automated client",
        "Many authentications failed in a short time, far above the accepted number.",
        "MEDIUM",
        (
            "Check whether {subject} belongs to a known integration with an expired credential.",
            "Look for successful sign ins from {subject} after the failures.",
        ),
    ),
    "deletes_5m": (
        "A bulk operation, script error or misuse by {subject}",
        "The number of deletions is far above what is usual for this client or its peers.",
        "MEDIUM",
        (
            "Ask the owner of {subject} whether a bulk deletion was planned.",
            "Check that a current backup of the deleted records exists.",
        ),
    ),
    "owners_15m": (
        "{subject} read many records in sequence; an integration export and missing object level "
        "authorisation are both possible",
        "The number of different records or owners is far above the usual level of this client.",
        "LOW",
        (
            "Check whether {subject} is allowed to read records of all these owners.",
            "Test object level authorisation of the affected endpoint with a second account.",
        ),
    ),
    "unauth_success_15m": (
        "An authentication check on {subject} was removed or bypassed",
        "The endpoint answered successfully although the requests carried no credentials.",
        "MEDIUM",
        (
            "Request {subject} without credentials and compare the answer with the intended behaviour.",
            "Review recent changes to the authentication configuration of {subject}.",
        ),
    ),
}
_BY_METRIC["writes_5m"] = _BY_METRIC["deletes_5m"]
_BY_METRIC["resources_5m"] = _BY_METRIC["owners_15m"]
_METRIC_ORDER = (
    ("auth_failures_5m",),
    ("deletes_5m", "writes_5m"),
    ("owners_15m", "resources_5m"),
    ("unauth_success_15m",),
)


@dataclass(frozen=True)
class Rule:
    cause: str
    reasoning: str
    confidence: str
    evidence_ids: tuple[str, ...]
    checks: tuple[str, str]


def _degradation_rules(evidence: Sequence[ReportEvidence]) -> Iterator[Rule]:
    first = next((item for item in evidence if item.kind == "FIRST_DEGRADATION"), None)
    if first is None:
        return
    observed = [item for item in evidence if item.metric is not None]
    failing = [item for item in observed if item.metric == "ratio_5xx_5m"]
    followers = [item for item in evidence if item.kind == "DEGRADATION"]
    traffic = next((item for item in evidence if item.kind == "TRAFFIC_CHANGE"), None)
    traffic_changed = traffic is not None and not traffic.text.startswith("No notable")
    if (first.metric or "").startswith("p9") and (failing or followers):
        related = [item.id for item in [first, *followers, *failing]]
        yield Rule(
            f"A dependency of {first.subject} became slow and callers were affected",
            "The latency of the first endpoint rose before errors or other endpoints followed.",
            "MEDIUM",
            tuple(dict.fromkeys(related))[:8],
            (
                f"Check the database and external services that {first.subject} depends on.",
                "Compare connection pool usage and timeouts with the start of the slow responses.",
            ),
        )
    if len({item.subject for item in failing}) == 1 and not traffic_changed:
        subject = failing[0].subject
        yield Rule(
            f"A recent change to {subject} or its configuration",
            "Server errors are limited to one endpoint and no change of traffic came before.",
            "MEDIUM",
            (failing[0].id,),
            (
                f"Compare the start of the errors with recent deployments of {subject}.",
                f"Read the application log of {subject} for the first failing requests.",
            ),
        )
    spike = next(
        (i for i in observed if i.metric == "requests_5m" and (i.observed or 0) > (i.expected_high or 0)),
        None,
    )
    rising = traffic if traffic is not None and "rose" in traffic.text else None
    calm = traffic is not None and not traffic_changed
    source = rising or (spike if spike is not None and spike.at <= first.at and not calm else None)
    if source is not None:
        yield Rule(
            "Load above the usual level exhausted capacity",
            "The request volume was already above its usual level when the degradation started.",
            "MEDIUM",
            (source.id, first.id),
            (
                "Check processor, memory and connection limits during the time of high traffic.",
                "Find out which clients caused the additional requests.",
            ),
        )


def _rules(evidence: Sequence[ReportEvidence]) -> Iterator[Rule]:
    yield from _degradation_rules(evidence)
    for metrics in _METRIC_ORDER:
        matching = [item for item in evidence if item.metric in metrics]
        if not matching:
            continue
        strongest = max(matching, key=lambda item: item.observed or 0.0)
        cause, reasoning, confidence, checks = _BY_METRIC[metrics[0]]
        subject = strongest.subject
        yield Rule(
            _capital(cause.format(subject=subject)),
            reasoning,
            confidence,
            tuple(item.id for item in matching)[:8],
            (checks[0].format(subject=subject), checks[1].format(subject=subject)),
        )


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


def _shorten(text: str, length: int) -> str:
    return text if len(text) <= length else text[: length - 1].rstrip() + "…"


def template_report(evidence: Sequence[ReportEvidence]) -> ReportContent:
    observed = [item for item in evidence if item.metric is not None]
    first = next((item for item in evidence if item.kind == "FIRST_DEGRADATION"), None)
    rules = list(_rules(evidence)) or [
        Rule(
            "The evidence does not point to a single cause",
            "The observed values are unusual, but no known pattern explains all of them.",
            "LOW",
            (observed[0].id,),
            (
                "Compare the time of the first event with deployments and configuration changes.",
                "Check whether the affected client or endpoint has a planned change of use.",
            ),
        )
    ]
    subjects = list(dict.fromkeys(item.subject for item in observed))
    summary = f"{len(observed)} unusual pattern{'s' if len(observed) > 1 else ''} {REVIEW}, "
    started = min(item.at for item in evidence)
    summary += f"starting at {started:%H:%M} UTC and affecting {', '.join(subjects[:3])}"
    summary += f" and {len(subjects) - 3} more." if len(subjects) > 3 else "."
    if first is not None:
        summary += f" {first.subject} was the first endpoint to degrade."

    happened = [item for item in evidence if item.kind != "DETECTION"] or observed
    causes = [
        LikelyCause(
            rank=rank,
            cause=_shorten(rule.cause, 200),
            reasoning=rule.reasoning,
            confidence=rule.confidence,  # type: ignore[arg-type]
            evidence_ids=list(rule.evidence_ids),
        )
        for rank, rule in enumerate(rules[:4], start=1)
    ]
    checks = list(dict.fromkeys(_shorten(check, 300) for rule in rules for check in rule.checks))
    return ReportContent(
        summary=_shorten(summary, 600),
        what_happened=[
            ReportStatement(text=_shorten(f"{item.at:%H:%M} UTC: {item.text}", 400), evidence_ids=[item.id])
            for item in sorted(happened[:6], key=lambda item: item.at)
        ],
        evidence_shows=[
            ReportStatement(text=_shorten(item.text, 400), evidence_ids=[item.id]) for item in observed[:6]
        ],
        likely_causes=causes,
        next_checks=checks[:6],
    )
