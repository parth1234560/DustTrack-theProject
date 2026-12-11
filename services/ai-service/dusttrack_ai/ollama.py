"""Ollama inference provider (Qwen2.5-VL-3B-Instruct, Q4_K_M).

Ollama runs as its own container (Docker Compose service "ollama") or its own
Kubernetes Deployment (Service "ollama-inference"). This module only talks to
it over HTTP; no Ollama binary or model weight is part of this image.

Endpoint and model come from the environment (OLLAMA_BASE_URL, OLLAMA_MODEL),
so the same image runs locally and on EKS.

Request: POST {OLLAMA_BASE_URL}/api/chat, non-streaming, the photo as a base64
image on the user message, temperature 0 and a JSON-schema "format" so the
model emits the exact assessment shape. The reply is still validated strictly
(parse_model_output) before it leaves the service.

Failure mapping (never a fake result):
* Ollama unreachable           -> 503 OLLAMA_UNAVAILABLE   (one quick reconnect attempt)
* Inference too slow           -> 504 OLLAMA_TIMEOUT
* Model not pulled yet         -> 503 OLLAMA_MODEL_NOT_READY
* Ollama out of memory / 5xx   -> 503 OLLAMA_ERROR
* Request rejected (4xx)       -> 502 OLLAMA_BAD_REQUEST
* Invalid JSON twice           -> 502 INVALID_MODEL_RESPONSE
"""

from __future__ import annotations

import base64
import io
import logging
import time

import httpx
from PIL import Image, ImageOps

from .config import Settings
from .prompt import SYSTEM_PROMPT, build_user_prompt
from .providers import ProviderError, ProviderResult, parse_model_output
from .schemas import ModelAssessment

logger = logging.getLogger(__name__)

# Same bomb guard as the backend; it has already validated the upload.
Image.MAX_IMAGE_PIXELS = 40_000_000


def downscale_image(image: bytes, max_side: int) -> bytes:
    """Shrink the photo so its longest side is at most ``max_side`` pixels.

    Keeps the request to Ollama small (Ollama itself rescales every image to a
    fixed token budget, so this does not change inference time). Returns the original
    bytes when no shrinking is needed (or when ``max_side`` is 0). EXIF
    orientation is applied so the model sees the photo upright.
    """
    if max_side <= 0:
        return image
    with Image.open(io.BytesIO(image)) as img:
        img = ImageOps.exif_transpose(img)
        if max(img.size) <= max_side:
            return image
        img = img.convert("RGB")
        img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=90)
        return out.getvalue()


_REPAIR_PROMPT = ("Your previous reply was not a valid JSON object with the required keys and values. "
                  "Reply again with ONLY the JSON object in exactly the requested shape.")


def assessment_json_schema() -> dict:
    """JSON schema passed to Ollama's structured-output "format" parameter.

    Property order matters: Ollama generates the fields in this order, so the
    model first describes what it sees (observations, explanation) and only then
    commits to a severity. With severity first, the small model picked a
    severity blind and then justified it, which biased it towards MEDIUM/LOW.
    """
    properties = {
        "road_visible": {"type": "boolean"},
        "observations": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 6},
        "explanation": {"type": "string"},
        "severity": {"type": "string", "enum": ["LOW", "MEDIUM", "HIGH"]},
        "assessment_confidence": {"type": "string", "enum": ["LOW", "MEDIUM", "HIGH"]},
        "recommended_action": {"type": "string"},
    }
    assert set(properties) == set(ModelAssessment.model_fields), "schema out of sync with ModelAssessment"
    return {"type": "object", "properties": properties, "required": list(properties)}


def _ollama_error(response: httpx.Response) -> str:
    try:
        message = response.json().get("error", "")
    except ValueError:
        message = response.text
    return " ".join(str(message).split())[:300]


class OllamaProvider:
    name = "ollama"

    def __init__(self, settings: Settings, http_client: httpx.Client | None = None, clock=time.monotonic,
                 sleep=time.sleep):
        self.settings = settings
        self.model_id = settings.ollama_model
        self.base_url = settings.ollama_base_url
        self._http = http_client
        self._clock = clock
        self._sleep = sleep

    # ------------------------------------------------------------------ HTTP

    def _request(self, method: str, path: str, timeout: float, **kwargs) -> httpx.Response:
        client = self._http or httpx.Client()
        try:
            return client.request(method, f"{self.base_url}{path}",
                                  timeout=httpx.Timeout(timeout, connect=min(timeout,
                                                        self.settings.ollama_connect_timeout_seconds)), **kwargs)
        finally:
            if client is not self._http:
                client.close()

    def _log(self, level: int, message: str, category: str, **fields) -> None:
        # Operational metadata only: never prompt text or image bytes.
        logger.log(level, message, extra={"provider": self.name, "model": self.model_id, "category": category,
                                          **fields})

    # ------------------------------------------------------------------ readiness

    def readiness(self) -> dict:
        """Is Ollama reachable and is the configured model present? (No inference.)"""
        result = {"ollama_reachable": False, "model_available": False, "model": self.model_id,
                  "base_url": self.base_url}
        try:
            version = self._request("GET", "/api/version", 5.0)
            result["ollama_reachable"] = version.status_code == 200
            if result["ollama_reachable"]:
                result["ollama_version"] = version.json().get("version")
            show = self._request("POST", "/api/show", 10.0, json={"model": self.model_id})
            if show.status_code == 200:
                result["model_available"] = True
                details = show.json().get("details") or {}
                result["quantization"] = details.get("quantization_level")
                result["parameter_size"] = details.get("parameter_size")
            elif show.status_code != 404:
                result["error"] = f"HTTP {show.status_code}: {_ollama_error(show)}"
        except (httpx.HTTPError, ValueError) as exc:
            result["error"] = type(exc).__name__
        return result

    def health_info(self) -> dict:
        return {"base_url": self.base_url}

    # ------------------------------------------------------------------ inference

    def build_payload(self, image: bytes, media_type: str, context: dict, repair_of: str | None = None) -> dict:
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": build_user_prompt(context),
             "images": [base64.b64encode(image).decode("ascii")]},
        ]
        if repair_of is not None:
            messages += [{"role": "assistant", "content": repair_of[:2000]},
                         {"role": "user", "content": _REPAIR_PROMPT}]
        return {
            "model": self.model_id,
            "messages": messages,
            "stream": False,
            "format": assessment_json_schema() if self.settings.ollama_structured_output else "json",
            "keep_alive": self.settings.ollama_keep_alive,
            "options": self._options(),
        }

    def _options(self) -> dict:
        options = {"temperature": 0, "num_predict": self.settings.ollama_num_predict,
                   "num_ctx": self.settings.ollama_num_ctx}
        if self.settings.ollama_num_thread:
            options["num_thread"] = self.settings.ollama_num_thread
        return options

    def _chat(self, payload: dict, deadline: float) -> str:
        attempts = 0
        while True:
            remaining = deadline - self._clock()
            if remaining < 1:
                raise ProviderError(504, "OLLAMA_TIMEOUT", "Ollama inference exceeded its time budget")
            started = self._clock()
            try:
                response = self._request("POST", "/api/chat", min(self.settings.ollama_timeout_seconds, remaining),
                                         json=payload)
                break
            except httpx.TimeoutException:
                self._log(logging.WARNING, "Ollama request timed out", "timeout")
                raise ProviderError(504, "OLLAMA_TIMEOUT",
                                    f"Ollama did not finish within {self.settings.ollama_timeout_seconds:.0f}s "
                                    "(CPU inference on large images can be slow)")
            except httpx.TransportError as exc:
                attempts += 1
                self._log(logging.WARNING, f"Ollama connection failed ({type(exc).__name__})", "connection",
                          retry_count=attempts - 1)
                if attempts > self.settings.ollama_connect_retries:
                    raise ProviderError(503, "OLLAMA_UNAVAILABLE",
                                        f"Cannot reach the Ollama inference service at {self.base_url} "
                                        f"({type(exc).__name__})")
                self._sleep(min(2.0, max(0.0, deadline - self._clock() - 1)))

        status = response.status_code
        if status != 200:
            message = _ollama_error(response)
            self._log(logging.WARNING, f"Ollama returned HTTP {status}", "http_error", http_status=status)
            if status == 404:
                raise ProviderError(503, "OLLAMA_MODEL_NOT_READY",
                                    f"Model {self.model_id} is not available in Ollama yet (still being pulled?)")
            if status >= 500:
                raise ProviderError(503, "OLLAMA_ERROR", f"Ollama inference failed: {message or f'HTTP {status}'}")
            raise ProviderError(502, "OLLAMA_BAD_REQUEST", f"Ollama rejected the request: {message or f'HTTP {status}'}")
        try:
            body = response.json()
        except ValueError:
            raise ProviderError(502, "INVALID_MODEL_RESPONSE", "Ollama returned non-JSON output")
        text = ((body.get("message") or {}).get("content") or "") if isinstance(body, dict) else ""
        self._log(logging.INFO, "Ollama inference finished", "ok", done_reason=body.get("done_reason"),
                  prompt_tokens=body.get("prompt_eval_count"), completion_tokens=body.get("eval_count"),
                  duration_ms=round((self._clock() - started) * 1000, 1))
        if body.get("done_reason") == "length" and not text.strip().endswith("}"):
            raise ProviderError(502, "INVALID_MODEL_RESPONSE", "Model output was truncated (num_predict)")
        if not text.strip():
            raise ProviderError(502, "INVALID_MODEL_RESPONSE", "Model returned no text")
        return text

    def assess(self, image: bytes, media_type: str, context: dict) -> ProviderResult:
        deadline = self._clock() + self.settings.ollama_total_deadline_seconds
        try:
            image = downscale_image(image, self.settings.ollama_image_max_side)
        except (OSError, ValueError, Image.DecompressionBombError):
            raise ProviderError(400, "INVALID_IMAGE", "The image could not be decoded")
        previous_text = None
        last_error: ProviderError | None = None
        for attempt in range(1, self.settings.ollama_parse_attempts + 1):
            text = self._chat(self.build_payload(image, media_type, context, repair_of=previous_text), deadline)
            try:
                return ProviderResult(parse_model_output(text), self.model_id, self.name, simulated=False)
            except ProviderError as exc:
                last_error, previous_text = exc, text
                self._log(logging.WARNING, f"Model output rejected (attempt {attempt}): {exc.message}",
                          "invalid_output")
        raise last_error
