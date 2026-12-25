from __future__ import annotations

from app.core.schemas import Severity
from app.detection import defaults as d
from app.detection.types import (
    ActorWindow,
    Candidate,
    DetectionType,
    FeatureDeviation,
    Need,
    RollupWindow,
    ServiceContext,
    SubjectKind,
)
from app.detection.wording import title


def explanation_rows(deviations: list[FeatureDeviation]) -> tuple[dict[str, object], ...]:
    return tuple(
        {
            "feature": item.feature,
            "value": round(item.value, 4),
            "usual": round(item.usual, 4),
            "z": round(item.z, 2),
        }
        for item in deviations
    )


class BehaviouralOutlier:
    type = DetectionType.BEHAVIOURAL_OUTLIER
    needs = frozenset({Need.ACTORS_5M})
    window_minutes = 5
    consecutive = 2

    def run(self, service: ServiceContext, window: RollupWindow) -> list[Candidate]:
        model = service.model
        if model is None or service.learning_completed_at is None:
            return []
        threshold = service.thresholds[self.type]
        current = [
            actor
            for (kind, _), actor in sorted(window.actors_5m[0].items())
            if kind is SubjectKind.CLIENT and actor.request_count >= d.OUTLIER_MIN_REQUESTS
        ]
        found = []
        for actor, score in zip(current, model.score(current) if current else [], strict=True):
            if score < threshold or not self._also_before(service, window, actor):
                continue
            found.append(
                Candidate(
                    type=self.type,
                    subject_kind=SubjectKind.CLIENT,
                    subject_key=actor.key,
                    severity=Severity.MEDIUM if score >= d.OUTLIER_MEDIUM_SCORE else Severity.LOW,
                    title=title(f"Unusual overall behaviour of client {actor.key}"),
                    metric="outlier_score",
                    unit="score",
                    observed=score,
                    expected_low=0.0,
                    expected_high=threshold,
                    score=score,
                    threshold=threshold,
                    window_minutes=self.window_minutes,
                    rows=explanation_rows(model.explain(actor)),
                )
            )
        return found

    def _also_before(self, service: ServiceContext, window: RollupWindow, actor: ActorWindow) -> bool:
        assert service.model is not None
        threshold = service.thresholds[self.type]
        for index in range(1, self.consecutive):
            earlier = window.actors_5m[index].get((SubjectKind.CLIENT, actor.key))
            if earlier is None or earlier.request_count < d.OUTLIER_MIN_REQUESTS:
                return False
            if service.model.score([earlier])[0] < threshold:
                return False
        return True
