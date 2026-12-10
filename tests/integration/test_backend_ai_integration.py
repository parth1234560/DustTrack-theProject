"""Cross-service integration tests (in-process, no Docker, no Ollama server).

The REAL backend app talks to the REAL AI service app over HTTP (via the AI
app's TestClient as the backend's httpx client). Both share an image
directory exactly as the Compose volume / EKS RWX PVC does. The AI service uses
the real OllamaProvider; only Ollama's HTTP API is mocked (httpx.MockTransport).
"""

import base64
import io
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from dusttrack_ai.config import Settings as AISettings
from dusttrack_ai.main import create_app as create_ai_app
from dusttrack_ai.ollama import OllamaProvider
from dusttrack_backend.core.config import Settings as BackendSettings
from dusttrack_backend.main import create_app as create_backend_app
from dusttrack_backend.services.ai_client import AIClient

TOKEN = "integration-internal-token"
MODEL = "qwen2.5vl:3b-q4_K_M"
MODEL_JSON = {
    "road_visible": True, "severity": "MEDIUM",
    "observations": ["Visible dust layer along the kerb", "Loose soil near the median"],
    "recommended_action": "Schedule sweeping within the normal cycle",
    "explanation": "A visible but patchy dust layer, so severity is MEDIUM.",
    "assessment_confidence": "HIGH",
}


def jpeg_bytes(color=(120, 100, 70)):
    buffer = io.BytesIO()
    Image.new("RGB", (80, 60), color).save(buffer, format="JPEG")
    return buffer.getvalue()


def ai_settings(uploads, **update):
    return AISettings(image_root=str(uploads), internal_api_token=TOKEN, log_level="WARNING",
                      ollama_base_url="http://ollama:11434", ollama_model=MODEL, **update)


def ollama(handler, settings):
    """Real OllamaProvider whose HTTP calls go to `handler` instead of a server."""
    def route(request):
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "test"})
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"details": {"quantization_level": "Q4_K_M"}})
        return handler(request)

    return OllamaProvider(settings, http_client=httpx.Client(transport=httpx.MockTransport(route)),
                          sleep=lambda s: None)


def answering(model_json=MODEL_JSON, seen=None):
    def handler(request):
        if seen is not None:
            seen.append(json.loads(request.content))
        return httpx.Response(200, json={"model": MODEL, "message": {"role": "assistant",
                                         "content": json.dumps(model_json)}, "done": True, "done_reason": "stop"})
    return handler


@pytest.fixture
def shared_dir(tmp_path):
    return tmp_path


def make_stack(shared_dir, handler=None):
    uploads = shared_dir / "uploads"
    settings = ai_settings(uploads)
    provider = ollama(handler or answering(), settings)
    ai_client_http = TestClient(create_ai_app(settings, provider=provider))
    backend_settings = BackendSettings(
        database_path=str(shared_dir / "db" / "dusttrack.db"),
        upload_dir=str(uploads),
        auth_secret="integration-secret-0123456789-abcdefghij",
        demo_inspector_password="insp",
        demo_supervisor_password="sup",
        internal_api_token=TOKEN,
        log_level="WARNING",
    )
    ai_client = AIClient("http://testserver", 10, TOKEN, http_client=ai_client_http)
    return TestClient(create_backend_app(backend_settings, ai_client=ai_client))


def login(client, user, pw):
    token = client.post("/api/auth/login", json={"username": user, "password": pw}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def submit(client, headers, segment_id="SEG-004", image=None):
    slot = client.post("/api/inspections/upload-url", json={"content_type": "image/jpeg"}, headers=headers).json()
    put = client.put(f"/api{slot['upload_url']}", content=image or jpeg_bytes(),
                     headers={**headers, "Content-Type": "image/jpeg"})
    assert put.status_code == 200, put.text
    response = client.post("/api/inspections", json={"segment_id": segment_id, "upload_id": slot["upload_id"],
                                                      "notes": "integration"}, headers=headers)
    assert response.status_code == 202, response.text
    return response.json()["id"]


def test_full_flow_with_ollama_assessment(shared_dir):
    seen = []
    with make_stack(shared_dir, answering(seen=seen)) as backend:
        inspector = login(backend, "inspector1", "insp")
        inspection_id = submit(backend, inspector, segment_id="SEG-006")

        body = backend.get(f"/api/inspections/{inspection_id}", headers=inspector).json()
        assert body["status"] == "COMPLETED"
        a = body["assessment"]
        assert a["provider"] == "ollama" and a["simulated"] is False and a["model"] == MODEL
        assert a["severity"] == "MEDIUM" and a["requires_human_review"] is False
        assert a["explanation"].startswith("A visible") and "SIMULATED" not in a["disclaimer"]
        assert body["priority"]["score"] == 50  # MEDIUM 35 + COLLECTOR 15

        supervisor = login(backend, "supervisor1", "sup")
        stats = backend.get("/api/dashboard/stats", headers=supervisor).json()
        assert stats["by_status"]["COMPLETED"] == 1 and stats["ai_provider_counts"] == {"ollama": 1}
    assert seen[0]["model"] == MODEL and seen[0]["stream"] is False


def test_ollama_receives_the_exact_photo_stored_by_the_backend(shared_dir):
    image = jpeg_bytes((10, 200, 30))
    seen = []
    with make_stack(shared_dir, answering(seen=seen)) as backend:
        inspector = login(backend, "inspector1", "insp")
        submit(backend, inspector, image=image)
    assert base64.b64decode(seen[0]["messages"][1]["images"][0]) == image


def test_wrong_internal_token_marks_failed_not_lost(shared_dir):
    uploads = shared_dir / "uploads"
    settings = ai_settings(uploads).model_copy(update={"internal_api_token": "other"})
    ai_http = TestClient(create_ai_app(settings, provider=ollama(answering(), settings)))
    backend_settings = BackendSettings(database_path=str(shared_dir / "db.sqlite"), upload_dir=str(uploads),
                                       auth_secret="x" * 40, demo_inspector_password="insp", log_level="WARNING")
    backend = TestClient(create_backend_app(backend_settings, ai_client=AIClient("http://testserver", 5, "wrong",
                                                                                 http_client=ai_http)))
    with backend:
        inspector = login(backend, "inspector1", "insp")
        inspection_id = submit(backend, inspector)
        body = backend.get(f"/api/inspections/{inspection_id}", headers=inspector).json()
        assert body["status"] == "FAILED" and body["failure_code"] == "UNAUTHORIZED"
        assert backend.get(f"/api/inspections/{inspection_id}/image", headers=inspector).status_code == 200


def test_ollama_down_surfaces_as_failed_then_retry_succeeds(shared_dir):
    state = {"down": True}

    def handler(request):
        if state["down"]:
            raise httpx.ConnectError("connection refused")
        return answering()(request)

    with make_stack(shared_dir, handler) as backend:
        inspector = login(backend, "inspector1", "insp")
        inspection_id = submit(backend, inspector)
        body = backend.get(f"/api/inspections/{inspection_id}", headers=inspector).json()
        assert body["status"] == "FAILED" and body["failure_code"] == "OLLAMA_UNAVAILABLE"
        assert body["assessment"] is None  # never a fake result

        state["down"] = False
        supervisor = login(backend, "supervisor1", "sup")
        assert backend.post(f"/api/inspections/{inspection_id}/retry", headers=supervisor).status_code == 202
        body = backend.get(f"/api/inspections/{inspection_id}", headers=supervisor).json()
        assert body["status"] == "COMPLETED" and body["attempts"] == 2 and body["assessment"]["provider"] == "ollama"


def test_model_not_pulled_yet_surfaces_as_failed(shared_dir):
    def handler(request):
        return httpx.Response(404, json={"error": f'model "{MODEL}" not found, try pulling it first'})

    with make_stack(shared_dir, handler) as backend:
        inspector = login(backend, "inspector1", "insp")
        inspection_id = submit(backend, inspector)
        body = backend.get(f"/api/inspections/{inspection_id}", headers=inspector).json()
    assert body["status"] == "FAILED" and body["failure_code"] == "OLLAMA_MODEL_NOT_READY"
    assert "not available" in body["failure_reason"]
