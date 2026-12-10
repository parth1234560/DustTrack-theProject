import base64
import io
import json

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from dusttrack_ai.config import Settings
from dusttrack_ai.main import create_app
from dusttrack_ai.providers import ProviderError, ProviderResult, parse_model_output
from dusttrack_ai.schemas import ModelAssessment


def jpeg(color=(140, 120, 90)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (32, 32), color).save(buffer, format="JPEG")
    return buffer.getvalue()


GOOD_MODEL_JSON = {
    "road_visible": True,
    "severity": "HIGH",
    "observations": ["Thick dust layer along the left shoulder", "Loose sand piles near the kerb"],
    "recommended_action": "Prioritize mechanical sweeping of this segment",
    "explanation": "Most of the shoulder is covered in dust, so severity is HIGH.",
    "assessment_confidence": "MEDIUM",
}


class StubProvider:
    """TEST DOUBLE ONLY (never shipped): records calls, returns a fixed assessment.
    Lets the endpoint/validation tests run without an Ollama server."""

    name = "ollama"
    model_id = "qwen2.5vl:3b-q4_K_M"

    def __init__(self):
        self.calls = []

    def assess(self, image, media_type, context):
        self.calls.append({"image": image, "media_type": media_type, "context": context})
        return ProviderResult(ModelAssessment.model_validate(GOOD_MODEL_JSON), self.model_id, self.name, False)

    def readiness(self):
        return {"ollama_reachable": True, "model_available": True, "model": self.model_id}


@pytest.fixture
def settings(tmp_path):
    root = tmp_path / "uploads"
    (root / "inspections" / "abc").mkdir(parents=True)
    (root / "inspections" / "abc" / "photo.jpg").write_bytes(jpeg())
    (tmp_path / "secret.txt").write_text("outside the image root")
    return Settings(image_root=str(root), log_level="WARNING", ollama_base_url="http://ollama.test:11434",
                    ollama_model="qwen2.5vl:3b-q4_K_M")


def app_with(settings, provider=None):
    return TestClient(create_app(settings, provider=provider or StubProvider()))


# ---------------------------------------------------------------- request validation


def test_health_is_liveness_only(settings):
    with app_with(settings) as client:
        body = client.get("/health").json()
    assert body["status"] == "ok" and body["provider"] == "ollama" and body["simulated"] is False
    assert body["model"] == "qwen2.5vl:3b-q4_K_M"


@pytest.mark.parametrize("payload", [
    {"inspection_id": "INS-1"},  # no image
    {"inspection_id": "INS-1", "image_reference": "a", "image_base64": "AAAA"},  # both
    {"inspection_id": "bad id!", "image_reference": "inspections/abc/photo.jpg"},
    {"inspection_id": "INS-1", "image_reference": "inspections/abc/photo.jpg", "media_type": "image/gif"},
    {"inspection_id": "INS-1", "image_base64": "not base64!!"},
])
def test_request_validation(settings, payload):
    with app_with(settings) as client:
        response = client.post("/internal/v1/assess", json=payload)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


@pytest.mark.parametrize("reference,status,code", [
    ("../secret.txt", 400, "INVALID_IMAGE_REFERENCE"),
    ("inspections/../../secret.txt", 400, "INVALID_IMAGE_REFERENCE"),
    ("/etc/passwd", 400, "INVALID_IMAGE_REFERENCE"),
    ("inspections/missing/photo.jpg", 404, "IMAGE_NOT_FOUND"),
])
def test_image_reference_is_sandboxed(settings, reference, status, code):
    with app_with(settings) as client:
        response = client.post("/internal/v1/assess", json={"inspection_id": "INS-1", "image_reference": reference})
    assert response.status_code == status and response.json()["error"]["code"] == code


def test_media_type_mismatch(settings):
    with app_with(settings) as client:
        response = client.post("/internal/v1/assess", json={
            "inspection_id": "INS-1", "image_reference": "inspections/abc/photo.jpg", "media_type": "image/png"})
    assert response.status_code == 415


def test_internal_token_enforced(settings):
    settings = settings.model_copy(update={"internal_api_token": "s3cret"})
    payload = {"inspection_id": "INS-1", "image_reference": "inspections/abc/photo.jpg"}
    with app_with(settings) as client:
        assert client.post("/internal/v1/assess", json=payload).status_code == 401
        assert client.post("/internal/v1/assess", json=payload, headers={"X-Internal-Token": "nope"}).status_code == 401
        assert client.post("/internal/v1/assess", json=payload, headers={"X-Internal-Token": "s3cret"}).status_code == 200


# ---------------------------------------------------------------- endpoint with a provider


def test_assess_passes_stored_image_and_context_to_provider(settings):
    provider = StubProvider()
    with app_with(settings, provider) as client:
        body = client.post("/internal/v1/assess", json={
            "inspection_id": "INS-1001", "image_reference": "inspections/abc/photo.jpg",
            "context": {"road_name": "Bawana Road", "road_category": "ARTERIAL"}}).json()
    assert provider.calls[0]["image"] == jpeg() and provider.calls[0]["media_type"] == "image/jpeg"
    assert provider.calls[0]["context"]["road_category"] == "ARTERIAL"
    assert body["provider"] == "ollama" and body["simulated"] is False and body["severity"] == "HIGH"
    assert body["requires_human_review"] is True and "PM2.5" in body["disclaimer"]


def test_assess_accepts_inline_base64(settings):
    provider = StubProvider()
    with app_with(settings, provider) as client:
        body = client.post("/internal/v1/assess", json={
            "inspection_id": "INS-2", "image_base64": base64.b64encode(jpeg()).decode()}).json()
    assert body["inspection_id"] == "INS-2" and provider.calls[0]["image"] == jpeg()


# ---------------------------------------------------------------- model output parsing


def test_parse_valid_output_with_code_fence():
    text = "```json\n" + json.dumps(GOOD_MODEL_JSON) + "\n```"
    assessment = parse_model_output(text)
    assert assessment.severity == "HIGH" and len(assessment.observations) == 2


def test_parse_normalises_case_and_surrounding_text():
    data = {**GOOD_MODEL_JSON, "severity": "medium", "assessment_confidence": "high"}
    assessment = parse_model_output("Here is the result: " + json.dumps(data))
    assert assessment.severity == "MEDIUM" and assessment.assessment_confidence == "HIGH"


@pytest.mark.parametrize("text", [
    "I cannot help with that.",
    "{not json}",
    json.dumps({**GOOD_MODEL_JSON, "severity": "EXTREME"}),
    json.dumps({**GOOD_MODEL_JSON, "observations": []}),
    json.dumps({k: v for k, v in GOOD_MODEL_JSON.items() if k != "recommended_action"}),
    json.dumps({**GOOD_MODEL_JSON, "recommended_action": "PM2.5 is about 180 µg/m3, clean now"}),
])
def test_parse_rejects_invalid_output(text):
    with pytest.raises(ProviderError) as exc:
        parse_model_output(text)
    assert exc.value.code == "INVALID_MODEL_RESPONSE" and exc.value.status_code == 502


def test_parse_drops_measurement_claims_from_observations():
    data = {**GOOD_MODEL_JSON, "observations": ["Dust on shoulder", "Estimated PM10 level is very high"]}
    assert parse_model_output(json.dumps(data)).observations == ["Dust on shoulder"]
