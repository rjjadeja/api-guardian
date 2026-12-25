from __future__ import annotations

from app.core.schemas import Severity
from app.detection import defaults as d
from app.detection.types import (
    ActorWindow,
    Baseline,
    Candidate,
    DetectionType,
    Need,
    RollupWindow,
    ServiceContext,
    SubjectKind,
)
from app.detection.wording import title
from app.detection.zscore import robust_z, sigma_count


def own_or_peers(service: ServiceContext, actor: ActorWindow, metric: str) -> Baseline | None:
    """History of the client itself, or of all clients. Addresses have no history of their own."""
    if actor.kind is SubjectKind.CLIENT and (own := service.baselines.client(actor.key, metric)):
        return own
    return service.baselines.peers(metric)


class DestructiveBurst:
    type = DetectionType.DESTRUCTIVE_BURST
    needs = frozenset({Need.ACTORS_5M})
    window_minutes = 5
    consecutive = 1

    def run(self, service: ServiceContext, window: RollupWindow) -> list[Candidate]:
        found = []
        for _, actor in sorted(window.actors_5m[0].items()):
            if actor.write_count == 0:
                continue
            candidate = self._deletes(service, actor) or self._writes(service, actor)
            if candidate:
                found.append(candidate)
        return found

    def _deletes(self, service: ServiceContext, actor: ActorWindow) -> Candidate | None:
        threshold = service.thresholds[self.type]
        if actor.sensitive_delete_count >= d.DESTRUCTIVE_SENSITIVE_CALLS:
            threshold /= 2
        return self._judge(
            service, actor, "delete", actor.delete_count, threshold, actor.sensitive_delete_count
        )

    def _writes(self, service: ServiceContext, actor: ActorWindow) -> Candidate | None:
        threshold = service.thresholds[self.type] * d.DESTRUCTIVE_WRITE_FACTOR
        return self._judge(service, actor, "write", actor.write_count, threshold, actor.sensitive_write_count)

    def _judge(
        self,
        service: ServiceContext,
        actor: ActorWindow,
        variant: str,
        count: int,
        threshold: float,
        sensitive: int,
    ) -> Candidate | None:
        metric = f"{variant}s_5m"
        # A request that failed to sign in has changed nothing.
        count = min(count, actor.request_count - actor.auth_failure_count)
        baseline = own_or_peers(service, actor, metric)
        if baseline is None or count < threshold * baseline.k:
            return None
        sigma = sigma_count(baseline.median, baseline.mad)
        z = robust_z(count, baseline.median, sigma)
        if z < d.DESTRUCTIVE_MIN_Z or count < d.DESTRUCTIVE_P99_FACTOR * baseline.p99:
            return None
        severity = Severity.HIGH if variant == "delete" else Severity.MEDIUM
        if sensitive >= d.DESTRUCTIVE_SENSITIVE_CALLS:
            severity = severity.raised()
        who = "client" if actor.kind is SubjectKind.CLIENT else "address"
        verb = "deletions" if variant == "delete" else "write requests"
        return Candidate(
            type=self.type,
            variant=variant,
            subject_kind=actor.kind,
            subject_key=actor.key,
            severity=severity,
            title=title(f"Unusual number of {verb} by {who} {actor.key}"),
            metric=metric,
            unit="count",
            observed=count,
            expected_low=0.0,
            expected_high=max(
                threshold * baseline.k,
                d.DESTRUCTIVE_P99_FACTOR * baseline.p99,
                baseline.median + d.DESTRUCTIVE_MIN_Z * sigma,
            ),
            score=z,
            threshold=threshold,
            baseline_scope=baseline.scope,
            window_minutes=self.window_minutes,
            rows=(
                {
                    "actor": actor.key,
                    "request_count": actor.request_count,
                    "write_count": actor.write_count,
                    "delete_count": actor.delete_count,
                    "sensitive_delete_count": actor.sensitive_delete_count,
                    "sensitive_write_count": actor.sensitive_write_count,
                },
            ),
        )
