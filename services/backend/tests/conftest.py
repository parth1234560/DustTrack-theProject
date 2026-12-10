import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from dusttrack_backend.core.config import Settings
from dusttrack_backend.main import create_app
from dusttrack_backend.services.ai_client import AIServiceError

INSPECTOR_PW = "test-inspector-pw"
SUPERVISOR_PW = "test-supervisor-pw"


class FakeAIClient:
    """Stands in for the AI service. Configure ``result`` or ``error``."""

    def __init__(self):
        self.calls = []
        self.error: AIServiceError | None = None
        self.result_override: dict | None = None
        self.severity = "HIGH"
        self.provider = "ollama"
        self.healthy = True

    def assess(self, inspection_id, image_reference, media_type, context):
        self.calls.append({"inspection_id": inspection_id, "image_reference": image_reference,
                           "media_type": media_type, "context": context})
        if self.error:
            raise self.error
        if self.result_override is not None:
            return self.result_override
        return {
            "inspection_id": inspection_id,
            "severity": self.severity,
            "observations": ["Visible dust accumulation", "Dust concentrated near roadside"],
            "recommended_action": "Prioritize road cleaning",
            "explanation": "Dust covers most of the visible shoulder.",
            "assessment_confidence": "MEDIUM",
            "requires_human_review": True,
            "model": "qwen2.5vl:3b-q4_K_M",
            "provider": self.provider,
            "simulated": False,
        }

    def health(self):
        return self.healthy


def make_image(fmt="JPEG", size=(64, 48), color=(150, 130, 100)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format=fmt)
    return buffer.getvalue()


@pytest.fixture
def settings(tmp_path):
    return Settings(
        database_path=str(tmp_path / "db" / "test.db"),
        upload_dir=str(tmp_path / "uploads"),
        auth_secret="test-secret-not-for-production-0123456789",
        demo_inspector_password=INSPECTOR_PW,
        demo_supervisor_password=SUPERVISOR_PW,
        max_upload_bytes=200_000,
        log_level="WARNING",
    )


@pytest.fixture
def fake_ai():
    return FakeAIClient()


@pytest.fixture
def client(settings, fake_ai):
    app = create_app(settings, ai_client=fake_ai)
    with TestClient(app) as test_client:
        yield test_client


def login(client, username, password):
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.fixture
def inspector(client):
    return login(client, "inspector1", INSPECTOR_PW)


@pytest.fixture
def supervisor(client):
    return login(client, "supervisor1", SUPERVISOR_PW)


def upload_image(client, headers, data=None, content_type="image/jpeg"):
    data = data if data is not None else make_image()
    slot = client.post("/api/inspections/upload-url", json={"content_type": content_type}, headers=headers)
    assert slot.status_code == 201, slot.text
    body = slot.json()
    put = client.put(f"/api{body['upload_url']}", content=data, headers={**headers, "Content-Type": content_type})
    return body, put


def submit_inspection(client, headers, segment_id="SEG-001", **extra):
    slot, put = upload_image(client, headers)
    assert put.status_code == 200, put.text
    payload = {"segment_id": segment_id, "upload_id": slot["upload_id"], "notes": "Test", **extra}
    return client.post("/api/inspections", json=payload, headers=headers)
