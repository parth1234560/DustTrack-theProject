"""Ollama provider tests with mocked HTTP (httpx.MockTransport). No Ollama server needed."""

import base64
import io
import json
import logging

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pydantic import ValidationError

from dusttrack_ai.config import Settings
from dusttrack_ai.main import create_app
from dusttrack_ai.ollama import OllamaProvider, assessment_json_schema
from dusttrack_ai.providers import ProviderError, build_provider

MODEL = "qwen2.5vl:3b-q4_K_M"
BASE = "http://ollama:11434"
GOOD = {
    "road_visible": True,
    "severity": "MEDIUM",
    "observations": ["Visible dust layer along the kerb", "Loose soil near the median"],
    "recommended_action": "Schedule sweeping within the normal cycle",
    "explanation": "A visible but patchy dust layer covers the edge of the road, so severity is MEDIUM.",
    "assessment_confidence": "HIGH",
}


def jpeg() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (24, 24), (140, 120, 90)).save(buffer, format="JPEG")
    return buffer.getvalue()


def chat(content, done_reason="stop"):
    return httpx.Response(200, json={
        "model": MODEL, "created_at": "2026-12-10T00:00:00Z",
        "message": {"role": "assistant", "content": content},
        "done": True, "done_reason": done_reason, "prompt_eval_count": 900, "eval_count": 120,
    })


class Clock:
    def __init__(self):
        self.now = 1000.0
        self.sleeps = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def settings(**overrides):
    values = {"ollama_base_url": BASE, "ollama_model": MODEL, "log_level": "WARNING", **overrides}
    return Settings(**values)


def provider_with(responses, **overrides):
    """responses: httpx.Response or Exception per call to /api/chat, consumed in order.
    /api/version and /api/show answer as a healthy server that has the model."""
    calls = []
    queue = list(responses)

    def handler(request):
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "0.0.0-test"})
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"details": {"quantization_level": "Q4_K_M", "parameter_size": "3.8B"}})
        calls.append(request)
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    clock = Clock()
    provider = OllamaProvider(settings(**overrides), http_client=httpx.Client(transport=httpx.MockTransport(handler)),
                              clock=clock.monotonic, sleep=clock.sleep)
    return provider, calls, clock


# ---------------------------------------------------------------- configuration


def test_base_url_and_model_must_come_from_environment():
    with pytest.raises(ValidationError):
        Settings(ollama_model=MODEL)  # no OLLAMA_BASE_URL
    with pytest.raises(ValidationError):
        Settings(ollama_base_url=BASE)  # no OLLAMA_MODEL
    with pytest.raises(ValidationError):
        Settings(ollama_base_url="ollama:11434", ollama_model=MODEL)  # not an URL


@pytest.mark.parametrize("other", ["mock", "bedrock", "openrouter", "auto"])
def test_only_ollama_provider_is_accepted(other):
    with pytest.raises(ValidationError):
        settings(ai_provider=other)


def test_same_code_takes_compose_or_eks_url():
    assert build_provider(settings()).base_url == "http://ollama:11434"
    eks = build_provider(settings(ollama_base_url="http://ollama-inference:11434/"))
    assert isinstance(eks, OllamaProvider) and eks.base_url == "http://ollama-inference:11434"


# ---------------------------------------------------------------- request shape


def test_request_sends_image_schema_and_deterministic_options():
    provider, calls, _ = provider_with([chat(json.dumps(GOOD))])
    result = provider.assess(jpeg(), "image/jpeg", {"road_category": "ARTERIAL"})
    request = calls[0]
    assert str(request.url) == f"{BASE}/api/chat" and request.method == "POST"
    body = json.loads(request.content)
    assert body["model"] == MODEL and body["stream"] is False
    assert body["messages"][0]["role"] == "system"
    user = body["messages"][1]
    assert user["role"] == "user" and "ARTERIAL" in user["content"]
    assert base64.b64decode(user["images"][0]) == jpeg()
    assert body["format"] == assessment_json_schema()
    assert body["options"]["temperature"] == 0 and body["options"]["num_ctx"] == 8192
    assert body["keep_alive"] == "30m"
    assert result.provider == "ollama" and result.simulated is False and result.model == MODEL
    assert result.assessment.severity == "MEDIUM"


def test_plain_json_mode_when_structured_output_disabled():
    provider, calls, _ = provider_with([chat(json.dumps(GOOD))], ollama_structured_output=False)
    provider.assess(jpeg(), "image/jpeg", {})
    assert json.loads(calls[0].content)["format"] == "json"


def test_schema_requires_every_assessment_field():
    assert set(assessment_json_schema()["required"]) == set(GOOD)


# ---------------------------------------------------------------- output handling


def test_invalid_output_is_repaired_with_second_request():
    provider, calls, _ = provider_with([chat("The road looks dusty."), chat(json.dumps(GOOD))])
    assert provider.assess(jpeg(), "image/jpeg", {}).assessment.severity == "MEDIUM"
    second = json.loads(calls[1].content)["messages"]
    assert second[-2]["role"] == "assistant" and "ONLY the JSON object" in second[-1]["content"]


def test_invalid_output_twice_is_502():
    provider, _, _ = provider_with([chat('{"severity": "EXTREME"}'), chat("{}")])
    with pytest.raises(ProviderError) as exc:
        provider.assess(jpeg(), "image/jpeg", {})
    assert exc.value.status_code == 502 and exc.value.code == "INVALID_MODEL_RESPONSE"


def test_truncated_output_is_rejected():
    provider, _, _ = provider_with([chat('{"road_visible": true, "sev', "length")] * 2)
    with pytest.raises(ProviderError) as exc:
        provider.assess(jpeg(), "image/jpeg", {})
    assert "truncated" in exc.value.message


def test_measurement_claims_are_filtered():
    data = {**GOOD, "observations": ["Dust on the shoulder", "PM2.5 looks like 150 ug/m3"]}
    provider, _, _ = provider_with([chat(json.dumps(data))])
    assert provider.assess(jpeg(), "image/jpeg", {}).assessment.observations == ["Dust on the shoulder"]


# ---------------------------------------------------------------- errors (never a fake result)


def test_unreachable_ollama_reconnects_once_then_503():
    provider, calls, clock = provider_with([httpx.ConnectError("refused")] * 2)
    with pytest.raises(ProviderError) as exc:
        provider.assess(jpeg(), "image/jpeg", {})
    assert exc.value.status_code == 503 and exc.value.code == "OLLAMA_UNAVAILABLE"
    assert BASE in exc.value.message and len(calls) == 2 and len(clock.sleeps) == 1


def test_connection_blip_then_success():
    provider, calls, _ = provider_with([httpx.ConnectError("refused"), chat(json.dumps(GOOD))])
    assert provider.assess(jpeg(), "image/jpeg", {}).provider == "ollama" and len(calls) == 2


def test_inference_timeout_is_504_and_not_retried():
    provider, calls, _ = provider_with([httpx.ReadTimeout("slow")])
    with pytest.raises(ProviderError) as exc:
        provider.assess(jpeg(), "image/jpeg", {})
    assert exc.value.status_code == 504 and exc.value.code == "OLLAMA_TIMEOUT" and len(calls) == 1


@pytest.mark.parametrize("status,error,http,code", [
    (404, 'model "qwen2.5vl:3b-q4_K_M" not found, try pulling it first', 503, "OLLAMA_MODEL_NOT_READY"),
    (500, "model requires more system memory (5.1 GiB) than is available (3.0 GiB)", 503, "OLLAMA_ERROR"),
    (400, "image: unknown format", 502, "OLLAMA_BAD_REQUEST"),
])
def test_ollama_http_errors_are_mapped(status, error, http, code):
    provider, calls, _ = provider_with([httpx.Response(status, json={"error": error})])
    with pytest.raises(ProviderError) as exc:
        provider.assess(jpeg(), "image/jpeg", {})
    assert exc.value.status_code == http and exc.value.code == code and len(calls) == 1
    if status != 404:
        assert error.split()[0] in exc.value.message  # Ollama's reason is passed through


def test_overall_deadline_stops_second_attempt():
    provider, calls, clock = provider_with([chat("nope")], ollama_total_deadline_seconds=5)
    original = provider._request

    def slow_request(*args, **kwargs):
        clock.now += 10  # first inference uses the whole budget
        return original(*args, **kwargs)

    provider._request = slow_request
    with pytest.raises(ProviderError) as exc:
        provider.assess(jpeg(), "image/jpeg", {})
    assert exc.value.code == "OLLAMA_TIMEOUT" and len(calls) == 1


def test_logs_contain_no_image_bytes(caplog):
    caplog.set_level(logging.DEBUG)
    provider, _, _ = provider_with([chat(json.dumps(GOOD))])
    provider.assess(jpeg(), "image/jpeg", {})
    text = caplog.text + " ".join(str(r.__dict__) for r in caplog.records)
    assert base64.b64encode(jpeg()).decode()[:40] not in text
    assert any(getattr(r, "model", None) == MODEL and getattr(r, "provider", None) == "ollama"
               for r in caplog.records)


# ---------------------------------------------------------------- readiness + endpoints


def _readiness_provider(version_status=200, show_status=200, exc=None):
    def handler(request):
        if exc:
            raise exc
        if request.url.path == "/api/version":
            return httpx.Response(version_status, json={"version": "0.13.0"})
        return httpx.Response(show_status, json={"details": {"quantization_level": "Q4_K_M"}}
                              if show_status == 200 else {"error": "model not found"})

    return OllamaProvider(settings(), http_client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_readiness_model_present():
    report = _readiness_provider().readiness()
    assert report["ollama_reachable"] and report["model_available"] and report["quantization"] == "Q4_K_M"


def test_readiness_model_still_downloading():
    report = _readiness_provider(show_status=404).readiness()
    assert report["ollama_reachable"] and not report["model_available"]


def test_readiness_ollama_down():
    report = _readiness_provider(exc=httpx.ConnectError("refused")).readiness()
    assert not report["ollama_reachable"] and not report["model_available"] and report["error"] == "ConnectError"


def _app(tmp_path, provider):
    root = tmp_path / "uploads" / "inspections" / "abc"
    root.mkdir(parents=True)
    (root / "photo.jpg").write_bytes(jpeg())
    return TestClient(create_app(settings(image_root=str(tmp_path / "uploads")), provider=provider))


@pytest.mark.parametrize("show_status,expected", [(200, 200), (404, 503)])
def test_ready_endpoint_reflects_model_availability(tmp_path, show_status, expected):
    with _app(tmp_path, _readiness_provider(show_status=show_status)) as client:
        response = client.get("/ready")
        health = client.get("/health")
    assert response.status_code == expected and response.json()["model"] == MODEL
    assert health.status_code == 200  # liveness does not depend on Ollama


def test_endpoint_returns_real_assessment(tmp_path):
    provider, _, _ = provider_with([chat(json.dumps(GOOD))])
    with _app(tmp_path, provider) as client:
        body = client.post("/internal/v1/assess", json={"inspection_id": "INS-1",
                                                        "image_reference": "inspections/abc/photo.jpg"}).json()
    assert body["provider"] == "ollama" and body["model"] == MODEL and body["simulated"] is False
    assert body["explanation"].startswith("A visible") and body["requires_human_review"] is False


def test_endpoint_ollama_down_is_503_error_not_fake_result(tmp_path):
    provider, _, _ = provider_with([httpx.ConnectError("refused")] * 2)
    with _app(tmp_path, provider) as client:
        response = client.post("/internal/v1/assess", json={"inspection_id": "INS-1",
                                                            "image_reference": "inspections/abc/photo.jpg"})
    assert response.status_code == 503
    body = response.json()
    assert body["error"]["code"] == "OLLAMA_UNAVAILABLE" and "severity" not in body


def test_schema_asks_for_observations_before_severity():
    # Ollama generates keys in schema order; deciding severity before describing
    # the photo biased the small model towards LOW/MEDIUM.
    from dusttrack_ai.ollama import assessment_json_schema
    keys = list(assessment_json_schema()["properties"])
    assert keys.index("observations") < keys.index("severity")
    assert keys.index("explanation") < keys.index("severity")
    assert assessment_json_schema()["required"] == keys


# ---------------------------------------------------------------- photo size and threads


def _photo(width, height) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (140, 120, 90)).save(buffer, format="JPEG")
    return buffer.getvalue()


def _sent_image(call) -> Image.Image:
    data = json.loads(call.content)["messages"][1]["images"][0]
    return Image.open(io.BytesIO(base64.b64decode(data)))


def test_large_photo_is_shrunk_before_inference():
    provider, calls, _ = provider_with([chat(json.dumps(GOOD))], ollama_image_max_side=640)
    provider.assess(_photo(4000, 3000), "image/jpeg", {})
    assert _sent_image(calls[0]).size == (640, 480)  # aspect ratio kept


def test_small_photo_is_sent_unchanged():
    small = _photo(500, 300)
    provider, calls, _ = provider_with([chat(json.dumps(GOOD))], ollama_image_max_side=640)
    provider.assess(small, "image/jpeg", {})
    assert base64.b64decode(json.loads(calls[0].content)["messages"][1]["images"][0]) == small


def test_shrinking_can_be_disabled():
    big = _photo(1200, 900)
    provider, calls, _ = provider_with([chat(json.dumps(GOOD))], ollama_image_max_side=0)
    provider.assess(big, "image/jpeg", {})
    assert _sent_image(calls[0]).size == (1200, 900)


def test_undecodable_image_is_400_without_calling_ollama():
    provider, calls, _ = provider_with([])
    with pytest.raises(ProviderError) as err:
        provider.assess(b"not an image", "image/jpeg", {})
    assert err.value.status_code == 400 and not calls


def test_num_thread_is_sent_only_when_configured():
    provider, calls, _ = provider_with([chat(json.dumps(GOOD)), chat(json.dumps(GOOD))])
    provider.assess(jpeg(), "image/jpeg", {})
    assert "num_thread" not in json.loads(calls[0].content)["options"]
    threaded, calls2, _ = provider_with([chat(json.dumps(GOOD))], ollama_num_thread=2)
    threaded.assess(jpeg(), "image/jpeg", {})
    assert json.loads(calls2[0].content)["options"]["num_thread"] == 2
