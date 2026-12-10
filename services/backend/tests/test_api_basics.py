from conftest import login


def test_health_reports_database_and_ai(client, fake_ai):
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["checks"] == {"database": "ok", "ai_service": "ok"}

    fake_ai.healthy = False
    body = client.get("/api/health").json()
    # AI outage is reported but does not make the backend unhealthy.
    assert body["status"] == "ok" and body["checks"]["ai_service"] == "unreachable"


def test_openapi_docs_available(client):
    assert client.get("/api/openapi.json").status_code == 200
    assert client.get("/api/docs").status_code == 200


def test_login_success_and_me(client, inspector):
    me = client.get("/api/auth/me", headers=inspector).json()
    assert me["username"] == "inspector1" and me["role"] == "inspector"


def test_login_rejects_bad_password(client):
    response = client.post("/api/auth/login", json={"username": "inspector1", "password": "wrong"})
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_CREDENTIALS"


def test_protected_routes_require_token(client):
    assert client.get("/api/segments").status_code == 401
    bad = client.get("/api/segments", headers={"Authorization": "Bearer not-a-token"})
    assert bad.status_code == 401 and bad.json()["error"]["code"] == "INVALID_TOKEN"


def test_tampered_token_rejected(client, inspector):
    token = inspector["Authorization"].split()[1]
    forged = token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB")
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {forged}"}).status_code == 401


def test_role_enforcement(client, inspector, supervisor):
    assert client.get("/api/dashboard/stats", headers=inspector).status_code == 403
    assert client.get("/api/dashboard/stats", headers=supervisor).status_code == 200
    forbidden = client.post("/api/inspections/upload-url", json={"content_type": "image/jpeg"}, headers=supervisor)
    assert forbidden.status_code == 403


def test_list_segments(client, inspector):
    body = client.get("/api/segments", headers=inspector).json()
    assert body["total"] == 8
    ids = [s["id"] for s in body["items"]]
    assert ids[:3] == ["SEG-001", "SEG-002", "SEG-003"]  # legacy seed IDs reused
    first = body["items"][0]
    assert first["name"] == "DTU Main Gate Road"
    assert first["coordinates"][0] == [77.1169, 28.7501]
    assert first["latest_inspection"] is None


def test_get_segment_and_404(client, inspector):
    assert client.get("/api/segments/SEG-004", headers=inspector).json()["road_category"] == "ARTERIAL"
    missing = client.get("/api/segments/NOPE", headers=inspector)
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "SEGMENT_NOT_FOUND"


def test_validation_error_envelope(client, inspector):
    response = client.post("/api/inspections", json={"segment_id": "SEG-001"}, headers=inspector)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_data_persists_across_app_restart(settings, fake_ai):
    from fastapi.testclient import TestClient

    from conftest import INSPECTOR_PW, submit_inspection
    from dusttrack_backend.main import create_app

    with TestClient(create_app(settings, ai_client=fake_ai)) as first:
        headers = login(first, "inspector1", INSPECTOR_PW)
        inspection_id = submit_inspection(first, headers).json()["id"]
    with TestClient(create_app(settings, ai_client=fake_ai)) as second:
        headers = login(second, "inspector1", INSPECTOR_PW)
        body = second.get(f"/api/inspections/{inspection_id}", headers=headers).json()
        assert body["status"] == "COMPLETED"
        assert second.get(f"/api/inspections/{inspection_id}/image", headers=headers).status_code == 200
