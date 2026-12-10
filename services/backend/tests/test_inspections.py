from datetime import datetime, timedelta, timezone

from conftest import submit_inspection, upload_image

from dusttrack_backend.models.domain import InspectionStatus
from dusttrack_backend.services.ai_client import AIServiceError


def test_inspection_lifecycle_to_completed(client, inspector, fake_ai):
    response = submit_inspection(client, inspector, inspector_dust_rating=2, latitude=28.751, longitude=77.119)
    assert response.status_code == 202
    created = response.json()
    assert created["status"] == "PENDING"  # response is sent before background processing

    body = client.get(f"/api/inspections/{created['id']}", headers=inspector).json()
    assert body["status"] == "COMPLETED"
    assert body["attempts"] == 1
    assert body["segment_name"] == "DTU Main Gate Road"
    assert body["assessment"]["severity"] == "HIGH"
    assert body["assessment"]["provider"] == "ollama" and body["assessment"]["simulated"] is False
    assert "PM2.5" in body["assessment"]["disclaimer"] and "SIMULATED" not in body["assessment"]["disclaimer"]
    assert body["priority"]["score"] == 75  # HIGH 60 + COLLECTOR 15 + ~0 age
    assert body["priority"]["category"] == "HIGH"
    assert body["priority"]["basis"] == "ai_assessment"

    # Backend sent the AI service a storage reference, not a client-supplied path.
    call = fake_ai.calls[0]
    assert call["inspection_id"] == created["id"]
    assert call["image_reference"].startswith("inspections/") and call["image_reference"].endswith("/photo.jpg")
    assert call["context"]["road_category"] == "COLLECTOR"


def test_inspection_image_served_with_auth(client, inspector):
    inspection_id = submit_inspection(client, inspector).json()["id"]
    image = client.get(f"/api/inspections/{inspection_id}/image", headers=inspector)
    assert image.status_code == 200 and image.headers["content-type"] == "image/jpeg"
    assert image.content.startswith(b"\xff\xd8\xff")
    assert client.get(f"/api/inspections/{inspection_id}/image").status_code == 401


def test_unknown_segment_rejected(client, inspector):
    response = submit_inspection(client, inspector, segment_id="SEG-999")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "SEGMENT_NOT_FOUND"


def test_upload_must_be_completed_and_single_use(client, inspector):
    slot = client.post("/api/inspections/upload-url", json={"content_type": "image/jpeg"}, headers=inspector).json()
    early = client.post("/api/inspections", json={"segment_id": "SEG-001", "upload_id": slot["upload_id"]},
                        headers=inspector)
    assert early.status_code == 409 and early.json()["error"]["code"] == "UPLOAD_INCOMPLETE"

    slot, put = upload_image(client, inspector)
    payload = {"segment_id": "SEG-001", "upload_id": slot["upload_id"]}
    assert client.post("/api/inspections", json=payload, headers=inspector).status_code == 202
    reused = client.post("/api/inspections", json=payload, headers=inspector)
    assert reused.status_code == 409 and reused.json()["error"]["code"] == "UPLOAD_ALREADY_USED"


def test_ai_failure_marks_failed_and_preserves_record(client, inspector, fake_ai):
    fake_ai.error = AIServiceError("AI_TIMEOUT", "AI service did not respond in time")
    inspection_id = submit_inspection(client, inspector, notes="keep me").json()["id"]

    body = client.get(f"/api/inspections/{inspection_id}", headers=inspector).json()
    assert body["status"] == "FAILED"
    assert body["failure_code"] == "AI_TIMEOUT"
    assert body["notes"] == "keep me"
    assert body["assessment"] is None and body["priority"] is None
    # Original image is preserved.
    assert client.get(f"/api/inspections/{inspection_id}/image", headers=inspector).status_code == 200


def test_retry_after_failure(client, inspector, fake_ai):
    fake_ai.error = AIServiceError("AI_UNAVAILABLE", "down")
    inspection_id = submit_inspection(client, inspector).json()["id"]
    assert client.get(f"/api/inspections/{inspection_id}", headers=inspector).json()["status"] == "FAILED"

    fake_ai.error = None
    retry = client.post(f"/api/inspections/{inspection_id}/retry", headers=inspector)
    assert retry.status_code == 202
    body = client.get(f"/api/inspections/{inspection_id}", headers=inspector).json()
    assert body["status"] == "COMPLETED"
    assert body["attempts"] == 2
    assert body["failure_code"] is None

    again = client.post(f"/api/inspections/{inspection_id}/retry", headers=inspector)
    assert again.status_code == 409


def test_all_hosted_models_unavailable_preserved_and_supervisor_can_retry(client, inspector, supervisor, fake_ai):
    fake_ai.error = AIServiceError("AI_UNAVAILABLE", "No hosted AI model is available right now (retry in about 60 s)")
    inspection_id = submit_inspection(client, inspector, notes="dust near gate", inspector_dust_rating=3).json()["id"]

    failed = client.get(f"/api/inspections/{inspection_id}", headers=supervisor).json()
    assert failed["status"] == "FAILED" and failed["failure_code"] == "AI_UNAVAILABLE"
    assert "retry in about 60 s" in failed["failure_reason"]
    assert failed["assessment"] is None and failed["notes"] == "dust near gate"

    # Later, the supervisor (not only the inspector) re-runs the analysis on the SAME inspection.
    fake_ai.error = None
    assert client.post(f"/api/inspections/{inspection_id}/retry", headers=supervisor).status_code == 202
    done = client.get(f"/api/inspections/{inspection_id}", headers=supervisor).json()
    assert done["status"] == "COMPLETED" and done["attempts"] == 2 and done["failure_code"] is None
    assert done["assessment"]["provider"] == "ollama" and done["assessment"]["simulated"] is False
    assert done["notes"] == "dust near gate" and done["inspector_dust_rating"] == 3
    assert fake_ai.calls[0]["image_reference"] == fake_ai.calls[1]["image_reference"]  # same stored photo


def test_invalid_ai_payload_marks_failed(client, inspector, fake_ai):
    fake_ai.result_override = {"inspection_id": "x", "severity": "EXTREME"}
    inspection_id = submit_inspection(client, inspector).json()["id"]
    body = client.get(f"/api/inspections/{inspection_id}", headers=inspector).json()
    assert body["status"] == "FAILED" and body["failure_code"] == "AI_INVALID_RESPONSE"


def test_ai_payload_for_wrong_inspection_rejected(client, inspector, fake_ai):
    payload = fake_ai.assess("INS-OTHER", "k", "image/jpeg", {})
    fake_ai.result_override = payload
    inspection_id = submit_inspection(client, inspector).json()["id"]
    assert client.get(f"/api/inspections/{inspection_id}", headers=inspector).json()["status"] == "FAILED"


def test_unexpected_processing_error_marks_failed(client, inspector, fake_ai):
    fake_ai.error = RuntimeError("boom")
    inspection_id = submit_inspection(client, inspector).json()["id"]
    body = client.get(f"/api/inspections/{inspection_id}", headers=inspector).json()
    assert body["status"] == "FAILED" and body["failure_code"] == "INTERNAL_ERROR"


def test_status_transitions_are_guarded(client, inspector):
    inspection_id = submit_inspection(client, inspector).json()["id"]
    repo = client.app.state.container.inspections
    # COMPLETED inspections cannot be pushed back into processing.
    assert not repo.transition(inspection_id, {InspectionStatus.PENDING}, InspectionStatus.PROCESSING)
    client.app.state.container.inspection_service.process(inspection_id)  # no-op, not PENDING
    assert repo.get(inspection_id).attempts == 1


def test_inspector_sees_only_own_inspections(client, inspector, supervisor):
    from conftest import login
    from dusttrack_backend.core.security import hash_password
    from dusttrack_backend.models.domain import Role, User

    mine = submit_inspection(client, inspector).json()["id"]
    client.app.state.container.users.upsert(User("USR-2", "inspector2", "Other", Role.INSPECTOR, hash_password("pw2")))
    other = login(client, "inspector2", "pw2")
    theirs = submit_inspection(client, other).json()["id"]

    own_list = client.get("/api/inspections", headers=inspector).json()
    assert [i["id"] for i in own_list["items"]] == [mine]
    assert client.get(f"/api/inspections/{theirs}", headers=inspector).status_code == 404
    assert client.get("/api/inspections", headers=supervisor).json()["total"] == 2


def test_list_filters_and_sorting(client, inspector, supervisor, fake_ai):
    fake_ai.severity = "LOW"
    low = submit_inspection(client, inspector, segment_id="SEG-002").json()["id"]
    fake_ai.severity = "HIGH"
    high = submit_inspection(client, inspector, segment_id="SEG-004").json()["id"]

    by_sev = client.get("/api/inspections?severity=HIGH", headers=supervisor).json()
    assert [i["id"] for i in by_sev["items"]] == [high]
    by_priority = client.get("/api/inspections?sort=priority", headers=supervisor).json()
    assert [i["id"] for i in by_priority["items"]] == [high, low]
    low_cat = client.get("/api/inspections?priority_category=LOW", headers=supervisor).json()
    assert [i["id"] for i in low_cat["items"]] == [low]
    assert client.get("/api/inspections?severity=EXTREME", headers=supervisor).status_code == 422


def test_supervisor_review_overrides_severity_and_priority(client, inspector, supervisor):
    inspection_id = submit_inspection(client, inspector).json()["id"]
    assert client.post(f"/api/inspections/{inspection_id}/review", json={"severity": "LOW"},
                       headers=inspector).status_code == 403
    reviewed = client.post(f"/api/inspections/{inspection_id}/review",
                           json={"severity": "LOW", "notes": "Shadow, not dust"}, headers=supervisor).json()
    assert reviewed["review"]["severity"] == "LOW"
    assert reviewed["effective_severity"] == "LOW"
    assert reviewed["assessment"]["severity"] == "HIGH"  # original AI output preserved
    assert reviewed["priority"]["basis"] == "supervisor_review"
    assert reviewed["priority"]["score"] == 25  # LOW 10 + COLLECTOR 15
    filtered = client.get("/api/inspections?severity=LOW", headers=supervisor).json()
    assert [i["id"] for i in filtered["items"]] == [inspection_id]


def test_dashboard_stats(client, inspector, supervisor, fake_ai):
    submit_inspection(client, inspector, segment_id="SEG-004")
    fake_ai.error = AIServiceError("AI_UNAVAILABLE", "down")
    submit_inspection(client, inspector, segment_id="SEG-002")

    stats = client.get("/api/dashboard/stats", headers=supervisor).json()
    assert stats["total_inspections"] == 2
    assert stats["by_status"]["COMPLETED"] == 1 and stats["by_status"]["FAILED"] == 1
    assert stats["by_severity"]["HIGH"] == 1
    assert stats["awaiting_review"] == 1
    assert stats["top_priority_segments"][0]["segment_id"] == "SEG-004"
    assert stats["top_priority_segments"][0]["priority_score"] == 85  # HIGH 60 + ARTERIAL 25
    assert stats["ai_provider_counts"] == {"ollama": 1}
    assert stats["segments_inspected"] == 2


def test_segment_list_shows_latest_inspection(client, inspector):
    inspection_id = submit_inspection(client, inspector, segment_id="SEG-003").json()["id"]
    segment = client.get("/api/segments/SEG-003", headers=inspector).json()
    assert segment["inspection_count"] == 1
    assert segment["latest_inspection"]["inspection_id"] == inspection_id
    assert segment["latest_inspection"]["priority_score"] == 65  # HIGH 60 + LOCAL 5
    assert segment["latest_inspection"]["priority_category"] == "HIGH"


def test_stale_inspections_recovered_as_failed(client, inspector):
    container = client.app.state.container
    inspection_id = submit_inspection(client, inspector).json()["id"]
    inspection = container.inspections.get(inspection_id)
    inspection.status = InspectionStatus.PROCESSING
    inspection.updated_at = datetime.now(timezone.utc) - timedelta(hours=1)
    container.inspections.save(inspection)

    assert container.inspection_service.recover_stale() == 1
    body = client.get(f"/api/inspections/{inspection_id}", headers=inspector).json()
    assert body["status"] == "FAILED" and body["failure_code"] == "PROCESSING_INTERRUPTED"


def test_ollama_assessment_persisted_with_explanation(client, inspector, fake_ai):
    inspection_id = submit_inspection(client, inspector).json()["id"]
    body = client.get(f"/api/inspections/{inspection_id}", headers=inspector).json()
    a = body["assessment"]
    assert a["provider"] == "ollama" and a["simulated"] is False and a["model"] == "qwen2.5vl:3b-q4_K_M"
    assert a["explanation"] == "Dust covers most of the visible shoulder."
    assert "PM2.5" in a["disclaimer"] and "SIMULATED" not in a["disclaimer"]


def test_assessment_from_any_other_provider_is_rejected(client, inspector, fake_ai):
    fake_ai.provider = "mock"  # e.g. a stale AI image still running the old mock provider
    inspection_id = submit_inspection(client, inspector).json()["id"]
    body = client.get(f"/api/inspections/{inspection_id}", headers=inspector).json()
    assert body["status"] == "FAILED" and body["failure_code"] == "AI_INVALID_RESPONSE"
    assert body["assessment"] is None


def test_assessment_without_explanation_still_accepted(client, inspector, fake_ai):
    payload = fake_ai.assess("placeholder", "k", "image/jpeg", {})
    payload.pop("explanation")

    class Echo:
        def assess(self, inspection_id, *args):
            return {**payload, "inspection_id": inspection_id}

    client.app.state.container.inspection_service.ai = Echo()
    inspection_id = submit_inspection(client, inspector).json()["id"]
    body = client.get(f"/api/inspections/{inspection_id}", headers=inspector).json()
    assert body["status"] == "COMPLETED" and body["assessment"]["explanation"] == ""
