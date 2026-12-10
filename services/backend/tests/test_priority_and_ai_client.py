from datetime import datetime, timedelta, timezone

import httpx
import pytest

from dusttrack_backend.models.domain import (
    AIAssessment,
    Inspection,
    InspectionStatus,
    Review,
    RoadCategory,
    Segment,
    Severity,
)
from dusttrack_backend.services.ai_client import AIClient, AIServiceError
from dusttrack_backend.services.priority import PRIORITY_RULES, calculate_priority

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)


def _segment(category=RoadCategory.ARTERIAL):
    return Segment("SEG-X", "Test Road", "W", category, 1.0, 0.0, 0.0, [[0, 0], [1, 1]])


def _inspection(severity=Severity.HIGH, confidence="MEDIUM", age_days=0.0, review=None):
    created = NOW - timedelta(days=age_days)
    return Inspection(
        id="INS-1", segment_id="SEG-X", inspector_id="U", upload_id="u", image_key="k",
        image_content_type="image/jpeg", status=InspectionStatus.COMPLETED, created_at=created, updated_at=created,
        assessment=AIAssessment(severity, ["obs"], "act", confidence, True, "m", "mock", True, created),
        review=review,
    )


@pytest.mark.parametrize("severity,category,expected_score,expected_cat", [
    (Severity.HIGH, RoadCategory.ARTERIAL, 85, "HIGH"),
    (Severity.MEDIUM, RoadCategory.COLLECTOR, 50, "MEDIUM"),
    (Severity.LOW, RoadCategory.LOCAL, 15, "LOW"),
    (Severity.MEDIUM, RoadCategory.LOCAL, 40, "MEDIUM"),
])
def test_priority_matrix(severity, category, expected_score, expected_cat):
    result = calculate_priority(_inspection(severity), _segment(category), NOW)
    assert (result.score, result.category) == (expected_score, expected_cat)
    assert [f.name for f in result.factors] == [
        "dust_severity", "assessment_confidence", "road_importance", "inspection_age"]


def test_age_increases_priority_and_is_capped():
    fresh = calculate_priority(_inspection(Severity.MEDIUM, age_days=0), _segment(RoadCategory.LOCAL), NOW)
    three_days = calculate_priority(_inspection(Severity.MEDIUM, age_days=3), _segment(RoadCategory.LOCAL), NOW)
    old = calculate_priority(_inspection(Severity.MEDIUM, age_days=60), _segment(RoadCategory.LOCAL), NOW)
    assert three_days.score == fresh.score + 6
    assert old.score == fresh.score + PRIORITY_RULES["age_points_max"]


def test_low_confidence_discount_only_without_review():
    unreviewed = calculate_priority(_inspection(Severity.HIGH, "LOW"), _segment(), NOW)
    assert unreviewed.score == 70  # 60*0.75 + 25
    review = Review(Severity.HIGH, "confirmed", "SUP", NOW)
    reviewed = calculate_priority(_inspection(Severity.HIGH, "LOW", review=review), _segment(), NOW)
    assert reviewed.score == 85 and reviewed.basis == "supervisor_review"


def test_score_clamped_to_100():
    rules = {**PRIORITY_RULES, "severity_points": {s: 95 for s in Severity}}
    assert calculate_priority(_inspection(age_days=30), _segment(), NOW, rules).score == 100


def test_no_assessment_no_priority():
    inspection = _inspection()
    inspection.assessment = None
    assert calculate_priority(inspection, _segment(), NOW) is None


# ---------- AI client error mapping ----------


def _client(handler):
    return AIClient("http://ai", 5, "tok", http_client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_ai_client_sends_reference_and_token():
    seen = {}

    def handler(request):
        seen["token"] = request.headers.get("x-internal-token")
        seen["body"] = request.read()
        return httpx.Response(200, json={"ok": True})

    assert _client(handler).assess("INS-1", "inspections/a/photo.jpg", "image/jpeg", {}) == {"ok": True}
    assert seen["token"] == "tok" and b"inspections/a/photo.jpg" in seen["body"]


def test_ai_client_timeout():
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(AIServiceError) as exc:
        _client(handler).assess("INS-1", "k", "image/jpeg", {})
    assert exc.value.code == "AI_TIMEOUT"


def test_ai_client_connection_error():
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(AIServiceError) as exc:
        _client(handler).assess("INS-1", "k", "image/jpeg", {})
    assert exc.value.code == "AI_UNAVAILABLE"


def test_ai_client_propagates_service_error_code():
    def handler(request):
        return httpx.Response(503, json={"error": {"code": "BEDROCK_THROTTLED", "message": "slow down"}})

    with pytest.raises(AIServiceError) as exc:
        _client(handler).assess("INS-1", "k", "image/jpeg", {})
    assert exc.value.code == "BEDROCK_THROTTLED" and exc.value.retryable


def test_ai_client_ai_unavailable_is_retryable_with_hint():
    def handler(request):
        return httpx.Response(503, headers={"Retry-After": "60"}, json={"error": {
            "code": "AI_UNAVAILABLE", "message": "No hosted AI model is available right now"}})

    with pytest.raises(AIServiceError) as exc:
        _client(handler).assess("INS-1", "k", "image/jpeg", {})
    assert exc.value.code == "AI_UNAVAILABLE" and exc.value.retryable and exc.value.retry_after == 60
    assert exc.value.message.endswith("(retry in about 60 s)")


def test_ai_client_rate_limit_429_is_retryable():
    def handler(request):
        return httpx.Response(429, headers={"Retry-After": "7200"}, json={"error": {
            "code": "OPENROUTER_DAILY_LIMIT", "message": "daily limit"}})

    with pytest.raises(AIServiceError) as exc:
        _client(handler).assess("INS-1", "k", "image/jpeg", {})
    assert exc.value.retryable and exc.value.retry_after == 7200 and "about 2 h" in exc.value.message


def test_ai_client_non_json():
    with pytest.raises(AIServiceError) as exc:
        _client(lambda r: httpx.Response(200, text="<html>")).assess("INS-1", "k", "image/jpeg", {})
    assert exc.value.code == "AI_INVALID_RESPONSE"
