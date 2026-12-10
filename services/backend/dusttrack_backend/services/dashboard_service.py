"""Supervisor dashboard statistics."""

from collections import Counter
from datetime import datetime, timezone

from ..models.domain import InspectionStatus
from ..repositories.base import InspectionRepository, SegmentRepository
from ..schemas.api import DashboardStats
from .priority import calculate_priority, effective_severity


def dashboard_stats(inspections: InspectionRepository, segments: SegmentRepository) -> DashboardStats:
    now = datetime.now(timezone.utc)
    all_inspections = inspections.list()
    segment_map = {s.id: s for s in segments.list()}

    by_status = Counter({status.value: 0 for status in InspectionStatus})
    by_severity = Counter({"LOW": 0, "MEDIUM": 0, "HIGH": 0})
    by_priority = Counter({"LOW": 0, "MEDIUM": 0, "HIGH": 0})
    providers = Counter()
    scores = []
    awaiting_review = 0
    latest_by_segment = {}

    for inspection in all_inspections:  # newest first
        by_status[inspection.status.value] += 1
        if inspection.status != InspectionStatus.COMPLETED:
            continue
        severity, _ = effective_severity(inspection)
        if severity:
            by_severity[severity.value] += 1
        if inspection.assessment:
            providers[inspection.assessment.provider] += 1
        if inspection.review is None:
            awaiting_review += 1
        segment = segment_map.get(inspection.segment_id)
        result = calculate_priority(inspection, segment, now) if segment else None
        if result:
            by_priority[result.category] += 1
            scores.append(result.score)
            latest_by_segment.setdefault(segment.id, (segment, inspection, result))

    top = sorted(latest_by_segment.values(), key=lambda entry: entry[2].score, reverse=True)[:5]
    return DashboardStats(
        total_inspections=len(all_inspections),
        by_status=dict(by_status),
        by_severity=dict(by_severity),
        by_priority=dict(by_priority),
        awaiting_review=awaiting_review,
        average_priority_score=round(sum(scores) / len(scores), 1) if scores else None,
        segments_total=len(segment_map),
        segments_inspected=len({i.segment_id for i in all_inspections}),
        top_priority_segments=[
            {
                "segment_id": seg.id,
                "segment_name": seg.name,
                "ward": seg.ward,
                "inspection_id": insp.id,
                "priority_score": res.score,
                "priority_category": res.category,
            }
            for seg, insp, res in top
        ],
        ai_provider_counts=dict(providers),
    )
