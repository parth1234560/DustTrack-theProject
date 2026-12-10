"""Cleaning-priority calculation: a transparent business rule, NOT AI.

    score = severity_points × confidence_multiplier
          + road_importance_points
          + age_points                      (clamped to 0..100)

* severity_points  — from the supervisor-reviewed severity if a review
  exists, otherwise from the AI visual assessment.
* confidence_multiplier — an unreviewed AI assessment with LOW confidence is
  discounted; a supervisor review always counts in full.
* road_importance_points — arterial roads carry more traffic and resuspend
  more dust, so they rank higher.
* age_points — an unresolved report becomes more urgent the longer it waits.

All weights live in PRIORITY_RULES so they can be changed in one place.
"""

from dataclasses import dataclass
from datetime import datetime, timezone

from ..models.domain import Inspection, RoadCategory, Segment, Severity

PRIORITY_RULES = {
    "severity_points": {Severity.LOW: 10, Severity.MEDIUM: 35, Severity.HIGH: 60},
    "low_confidence_multiplier": 0.75,
    "road_importance_points": {RoadCategory.ARTERIAL: 25, RoadCategory.COLLECTOR: 15, RoadCategory.LOCAL: 5},
    "age_points_per_day": 2.0,
    "age_points_max": 15.0,
    "category_thresholds": [(65, "HIGH"), (35, "MEDIUM"), (0, "LOW")],
}


@dataclass
class PriorityFactor:
    name: str
    value: str
    points: float
    explanation: str


@dataclass
class PriorityResult:
    score: int
    category: str
    factors: list[PriorityFactor]
    basis: str


def effective_severity(inspection: Inspection) -> tuple[Severity | None, str]:
    if inspection.review:
        return inspection.review.severity, "supervisor_review"
    if inspection.assessment:
        return inspection.assessment.severity, "ai_assessment"
    return None, "none"


def calculate_priority(inspection: Inspection, segment: Segment, now: datetime | None = None,
                       rules: dict = PRIORITY_RULES) -> PriorityResult | None:
    """Returns None when there is no assessment or review to score yet."""
    severity, basis = effective_severity(inspection)
    if severity is None:
        return None
    now = now or datetime.now(timezone.utc)

    severity_points = float(rules["severity_points"][severity])
    multiplier = 1.0
    if basis == "ai_assessment" and inspection.assessment.assessment_confidence == "LOW":
        multiplier = rules["low_confidence_multiplier"]
    severity_component = severity_points * multiplier

    road_points = float(rules["road_importance_points"][segment.road_category])

    age_days = max(0.0, (now - inspection.created_at).total_seconds() / 86400)
    age_points = min(rules["age_points_max"], age_days * rules["age_points_per_day"])

    score = int(round(max(0.0, min(100.0, severity_component + road_points + age_points))))
    category = next(label for threshold, label in rules["category_thresholds"] if score >= threshold)

    source = "supervisor review" if basis == "supervisor_review" else "AI visual assessment"
    factors = [
        PriorityFactor("dust_severity", severity.value, severity_points,
                       f"{severity.value} severity from the {source}"),
        PriorityFactor("assessment_confidence", f"x{multiplier:g}", round(severity_component - severity_points, 1),
                       "Unreviewed low-confidence AI assessment discounted" if multiplier < 1
                       else "No confidence discount applied"),
        PriorityFactor("road_importance", segment.road_category.value, road_points,
                       f"{segment.road_category.value.title()} road"),
        PriorityFactor("inspection_age", f"{age_days:.1f} days", round(age_points, 1),
                       f"+{rules['age_points_per_day']:g} per day unresolved, max {rules['age_points_max']:g}"),
    ]
    return PriorityResult(score=score, category=category, factors=factors, basis=basis)
