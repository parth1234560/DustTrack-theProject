"""HTTP client for the internal AI service."""

import logging

import httpx

logger = logging.getLogger(__name__)


class AIServiceError(Exception):
    """Raised when the AI service cannot produce a valid assessment."""

    def __init__(self, code: str, message: str, retryable: bool = True, retry_after: int | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.retry_after = retry_after  # seconds, from the AI service's Retry-After header


def _human(seconds: int) -> str:
    if seconds < 90:
        return f"{seconds} s"
    if seconds < 5400:
        return f"{round(seconds / 60)} min"
    return f"{round(seconds / 3600)} h"


class AIClient:
    def __init__(self, base_url: str, timeout_seconds: float, internal_token: str | None = None,
                 http_client: httpx.Client | None = None):
        self.base_url = base_url.rstrip("/")
        self.timeout = httpx.Timeout(timeout_seconds, connect=5.0)
        self.headers = {"X-Internal-Token": internal_token} if internal_token else {}
        self._http = http_client

    def _client(self) -> httpx.Client:
        return self._http or httpx.Client(timeout=self.timeout)

    def assess(self, inspection_id: str, image_reference: str, media_type: str, context: dict) -> dict:
        payload = {
            "inspection_id": inspection_id,
            "image_reference": image_reference,
            "media_type": media_type,
            "context": context,
        }
        client = self._client()
        try:
            response = client.post(f"{self.base_url}/internal/v1/assess", json=payload, headers=self.headers,
                                   timeout=self.timeout)
        except httpx.TimeoutException:
            raise AIServiceError("AI_TIMEOUT", "AI service did not respond in time")
        except httpx.HTTPError as exc:
            raise AIServiceError("AI_UNAVAILABLE", f"AI service unreachable: {type(exc).__name__}")
        finally:
            if client is not self._http:
                client.close()

        if response.status_code != 200:
            code, message = "AI_ERROR", f"AI service returned HTTP {response.status_code}"
            try:
                err = response.json().get("error", {})
                code = err.get("code", code)
                message = err.get("message", message)
            except ValueError:
                pass
            retry_after = response.headers.get("retry-after")
            retry_after = int(retry_after) if retry_after and retry_after.isdigit() else None
            if retry_after:
                message = f"{message} (retry in about {_human(retry_after)})"
            # 429 (rate limit) and 5xx are temporary; other 4xx mean our request was wrong.
            raise AIServiceError(code, message, retryable=response.status_code == 429 or response.status_code >= 500,
                                 retry_after=retry_after)

        try:
            return response.json()
        except ValueError:
            raise AIServiceError("AI_INVALID_RESPONSE", "AI service returned non-JSON output")

    def health(self) -> bool:
        client = self._client()
        try:
            return client.get(f"{self.base_url}/health", timeout=3.0).status_code == 200
        except httpx.HTTPError:
            return False
        finally:
            if client is not self._http:
                client.close()
