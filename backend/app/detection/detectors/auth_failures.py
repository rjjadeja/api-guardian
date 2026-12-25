from __future__ import annotations

from app.core.schemas import Severity
from app.detection import defaults as d
from app.detection.types import (
    ActorWindow,
    Candidate,
    DetectionType,
    Need,
    RollupWindow,
    ServiceContext,
    SubjectKind,
)
from app.detection.wording import title

METRIC = "auth_failures_5m"


class AuthFailureBurst:
    type = DetectionType.AUTH_FAILURE_BURST
    needs = frozenset({Need.ACTORS_5M})
    window_minutes = 5
    consecutive = 1

    def run(self, service: ServiceContext, window: RollupWindow) -> list[Candidate]:
        threshold = service.thresholds[self.type]
        many = [actor for actor in window.actors_5m[0].values() if actor.auth_failure_count >= threshold]
        clients = [actor for actor in many if actor.kind is SubjectKind.CLIENT]
        found = [
            self._report(service, actor)
            for actor in clients
            if _mostly_failing(actor) and not self._is_usual_for(service, actor)
        ]
        # The failures of a client also count for its address, but its other requests do not. So they are
        # judged once, with the requests and the history of the client, whatever the result was.
        found += [
            self._report(service, actor)
            for actor in many
            if actor.kind is SubjectKind.IP
            and _mostly_failing(actor)
            and not any(_same_burst(actor, client) for client in clients)
        ]
        return sorted(found, key=lambda c: (-c.observed, c.subject_kind, c.subject_key))

    def _is_usual_for(self, service: ServiceContext, actor: ActorWindow) -> bool:
        """A client that has retried an expired key for days is not news."""
        own = service.baselines.client(actor.key, METRIC)
        return own is not None and actor.auth_failure_count < d.AUTH_OWN_FACTOR * own.median

    def _report(self, service: ServiceContext, actor: ActorWindow) -> Candidate:
        threshold = service.thresholds[self.type]
        failures = actor.auth_failure_count
        own = service.baselines.client(actor.key, METRIC) if actor.kind is SubjectKind.CLIENT else None
        return Candidate(
            type=self.type,
            subject_kind=actor.kind,
            subject_key=actor.key,
            severity=Severity.HIGH if failures >= d.AUTH_HIGH_COUNT else Severity.MEDIUM,
            title=title(f"Many failed authentications from {_who(actor)}"),
            metric=METRIC,
            unit="count",
            observed=failures,
            expected_low=0.0,
            expected_high=max(threshold, d.AUTH_OWN_FACTOR * own.median) if own else threshold,
            threshold=threshold,
            baseline_scope=own.scope if own else None,
            window_minutes=self.window_minutes,
            rows=(
                {
                    "actor": actor.key,
                    "request_count": actor.request_count,
                    "auth_failure_count": failures,
                    "distinct_endpoints": actor.distinct_endpoints,
                },
            ),
        )


def _mostly_failing(actor: ActorWindow) -> bool:
    return actor.auth_failure_count >= d.AUTH_MIN_SHARE * actor.request_count


def _same_burst(first: ActorWindow, second: ActorWindow) -> bool:
    a, b = first.auth_failure_count, second.auth_failure_count
    return abs(a - b) <= d.AUTH_SAME_BURST * max(a, b)


def _who(actor: ActorWindow) -> str:
    return f"client {actor.key}" if actor.kind is SubjectKind.CLIENT else f"address {actor.key}"
