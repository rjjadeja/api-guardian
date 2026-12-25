"""All detectors, and the rules that apply to their combined result."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import replace

from app.detection.detectors.auth_failures import AuthFailureBurst
from app.detection.detectors.cross_tenant import CrossTenantAccess
from app.detection.detectors.destructive import DestructiveBurst
from app.detection.detectors.endpoints import NewEndpoint, QuietEndpoint
from app.detection.detectors.enumeration import Enumeration
from app.detection.detectors.errors import ErrorSpike
from app.detection.detectors.latency import LatencyDrift
from app.detection.detectors.outlier import BehaviouralOutlier
from app.detection.detectors.traffic import TrafficDrop, TrafficSpike
from app.detection.detectors.unauthenticated import UnauthenticatedSuccess
from app.detection.types import (
    Candidate,
    DetectionType,
    Detector,
    Need,
    RollupWindow,
    ServiceContext,
    SubjectKind,
)

logger = logging.getLogger(__name__)

DETECTORS: tuple[Detector, ...] = (
    TrafficSpike(),
    TrafficDrop(),
    ErrorSpike(),
    LatencyDrift(),
    AuthFailureBurst(),
    DestructiveBurst(),
    CrossTenantAccess(),
    Enumeration(),
    UnauthenticatedSuccess(),
    NewEndpoint(),
    QuietEndpoint(),
    BehaviouralOutlier(),
)
ALL_NEEDS: frozenset[Need] = frozenset().union(*(detector.needs for detector in DETECTORS))
MAX_CONSECUTIVE = max(detector.consecutive for detector in DETECTORS)
MAX_ROWS = 20

# Their own severity already depends on sensitivity, or must never rise because of it.
_NO_SENSITIVITY_STEP = frozenset(
    {
        DetectionType.TRAFFIC_SPIKE,
        DetectionType.BEHAVIOURAL_OUTLIER,
        DetectionType.DESTRUCTIVE_BURST,
        DetectionType.ENUMERATION,
        DetectionType.QUIET_ENDPOINT,
    }
)


def run_detectors(
    service: ServiceContext, window: RollupWindow, detectors: Sequence[Detector] = DETECTORS
) -> list[Candidate]:
    found: list[Candidate] = []
    for detector in detectors:
        try:
            found += detector.run(service, window)
        except Exception:
            logger.exception("detector failed", extra={"detector": detector.type})
    return _merge_outliers([_raise_for_sensitive(service, candidate) for candidate in found])


def _raise_for_sensitive(service: ServiceContext, candidate: Candidate) -> Candidate:
    if candidate.subject_kind is not SubjectKind.ENDPOINT or candidate.endpoint_id is None:
        return candidate
    endpoint = service.endpoints.get(candidate.endpoint_id)
    if endpoint is None or not endpoint.is_sensitive or candidate.type in _NO_SENSITIVITY_STEP:
        return candidate
    return replace(candidate, severity=candidate.severity.raised())


def _merge_outliers(found: list[Candidate]) -> list[Candidate]:
    """An outlier that a rule explains becomes evidence of that rule instead of a second detection."""
    outliers = {c.subject_key: c for c in found if c.type is DetectionType.BEHAVIOURAL_OUTLIER}
    if not outliers:
        return found
    explained = set()
    result = []
    for candidate in found:
        outlier = outliers.get(candidate.subject_key)
        if candidate.subject_kind is SubjectKind.CLIENT and outlier and candidate is not outlier:
            explained.add(candidate.subject_key)
            result.append(replace(candidate, rows=(*candidate.rows, *outlier.rows)[:MAX_ROWS]))
        else:
            result.append(candidate)
    return [
        c for c in result if c.type is not DetectionType.BEHAVIOURAL_OUTLIER or c.subject_key not in explained
    ]
