"""Converts domain records into API response schemas."""

from datetime import datetime

from ..models.domain import Inspection, Segment
from ..schemas.api import (
    AssessmentOut,
    InspectionOut,
    LatestInspectionSummary,
    PriorityFactorOut,
    PriorityOut,
    ReviewOut,
    SegmentOut,
)
from .priority import calculate_priority, effective_severity

AI_DISCLAIMER = (
    "Visual AI assessment of visible dust and debris only. It is not a PM2.5/PM10 or "
    "any other measured air-quality value. Supervisor review is required before acting."
)
SIMULATED_DISCLAIMER = (
    "SIMULATED assessment from the development mock provider. No AI model analysed this image."
)


def inspection_out(inspection: Inspection, segment: Segment | None, now: datetime | None = None) -> InspectionOut:
    priority = None
    if segment and inspection.status.value == "COMPLETED":
        result = calculate_priority(inspection, segment, now)
        if result:
            priority = PriorityOut(
                score=result.score,
                category=result.category,
                basis=result.basis,
                factors=[PriorityFactorOut(**vars(f)) for f in result.factors],
            )
    assessment = None
    if inspection.assessment:
        a = inspection.assessment
        assessment = AssessmentOut(
            **vars(a),
            disclaimer=SIMULATED_DISCLAIMER if a.simulated else AI_DISCLAIMER,
        )
    severity, _ = effective_severity(inspection)
    return InspectionOut(
        id=inspection.id,
        segment_id=inspection.segment_id,
        segment_name=segment.name if segment else None,
        inspector_id=inspection.inspector_id,
        status=inspection.status,
        notes=inspection.notes,
        inspector_dust_rating=inspection.inspector_dust_rating,
        latitude=inspection.latitude,
        longitude=inspection.longitude,
        attempts=inspection.attempts,
        failure_code=inspection.failure_code,
        failure_reason=inspection.failure_reason,
        image_url=f"/inspections/{inspection.id}/image",
        effective_severity=severity,
        assessment=assessment,
        review=ReviewOut(**vars(inspection.review)) if inspection.review else None,
        priority=priority,
        created_at=inspection.created_at,
        updated_at=inspection.updated_at,
    )


def segment_out(segment: Segment, inspections: list[Inspection], now: datetime | None = None) -> SegmentOut:
    """``inspections`` must be this segment's inspections, newest first."""
    latest = None
    if inspections:
        newest = inspections[0]
        severity, _ = effective_severity(newest)
        result = calculate_priority(newest, segment, now) if newest.status.value == "COMPLETED" else None
        latest = LatestInspectionSummary(
            inspection_id=newest.id,
            status=newest.status,
            severity=severity,
            priority_score=result.score if result else None,
            priority_category=result.category if result else None,
            created_at=newest.created_at,
        )
    return SegmentOut(**vars(segment), inspection_count=len(inspections), latest_inspection=latest)
