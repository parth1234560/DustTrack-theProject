"""DustTrack AI service (internal). Run: uvicorn --factory dusttrack_ai.main:create_app"""

import hmac
import json
import logging
import sys
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from . import __version__
from .config import Settings, get_settings
from .image_source import LocalImageSource, load_image
from .providers import AIProvider, ProviderError, build_provider, requires_human_review
from .schemas import AssessRequest, AssessResponse, ErrorResponse

logger = logging.getLogger("dusttrack_ai")


class _JsonFormatter(logging.Formatter):
    def format(self, record):
        entry = {"ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(), "level": record.levelname,
                 "service": "dusttrack-ai", "logger": record.name, "message": record.getMessage()}
        for key in ("inspection_id", "duration_ms", "provider", "model", "category", "retry_count", "http_status",
                    "error_code", "done_reason", "prompt_tokens", "completion_tokens"):
            if getattr(record, key, None) is not None:
                entry[key] = getattr(record, key)
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry)


def _configure_logging(level: str) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(_JsonFormatter())
    logging.getLogger().handlers = [handler]
    logging.getLogger().setLevel(level.upper())
    logging.getLogger("uvicorn.access").disabled = True


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


def create_app(settings: Settings | None = None, provider: AIProvider | None = None) -> FastAPI:
    settings = settings or get_settings()
    _configure_logging(settings.log_level)
    provider = provider or build_provider(settings)
    image_source = LocalImageSource(settings.image_root)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        logger.info("AI service started (provider=%s, model=%s, ollama=%s)", provider.name,
                    getattr(provider, "model_id", "?"), settings.ollama_base_url)
        if hasattr(provider, "readiness"):
            # Informational only: Ollama may still be pulling the model; /ready reports the live state.
            ready = await run_in_threadpool(provider.readiness)
            logger.info("Ollama readiness at startup: reachable=%s model_available=%s",
                        ready["ollama_reachable"], ready["model_available"])
        yield
        logger.info("AI service shutting down")

    app = FastAPI(
        title="DustTrack AI Service (internal)",
        version=__version__,
        description="Visual road-dust assessment with Qwen2.5-VL-3B-Instruct served by a separate Ollama "
                    "inference service. Internal only: not routed through the public frontend.",
        lifespan=lifespan,
    )

    @app.exception_handler(ProviderError)
    async def _provider_error(_: Request, exc: ProviderError):
        response = _error(exc.status_code, exc.code, exc.message)
        if exc.retry_after:
            response.headers["Retry-After"] = str(exc.retry_after)
        return response

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        first = exc.errors()[0] if exc.errors() else {}
        message = f"{'.'.join(str(p) for p in first.get('loc', []) if p != 'body')}: {first.get('msg', 'invalid')}"
        return _error(422, "VALIDATION_ERROR", message)

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
        logger.exception("Unhandled error on %s", request.url.path)
        return _error(500, "INTERNAL_ERROR", "Internal server error")

    def check_internal_token(x_internal_token: str | None = Header(default=None)):
        expected = settings.internal_api_token
        if expected and not hmac.compare_digest(x_internal_token or "", expected):
            raise ProviderError(401, "UNAUTHORIZED", "Missing or invalid internal service token")

    @app.get("/health", tags=["health"], summary="Liveness: the AI service process is up (does not call Ollama)")
    def health():
        body = {"status": "ok", "service": settings.service_name, "version": __version__,
                "provider": provider.name, "model": getattr(provider, "model_id", None), "simulated": False}
        if hasattr(provider, "health_info"):
            body.update(provider.health_info())
        return body

    @app.get("/ready", tags=["health"], responses={503: {"description": "Ollama or the model is not ready"}},
             summary="Readiness: Ollama is reachable and the configured model is available")
    def ready():
        report = provider.readiness() if hasattr(provider, "readiness") else {"model_available": True}
        ok = bool(report.get("ollama_reachable", True) and report.get("model_available"))
        return JSONResponse(status_code=200 if ok else 503, content={"status": "ready" if ok else "not_ready", **report})

    @app.post("/internal/v1/assess", response_model=AssessResponse, tags=["assessment"],
              responses={c: {"model": ErrorResponse} for c in (400, 401, 404, 413, 415, 422, 429, 502, 503, 504)},
              dependencies=[Depends(check_internal_token)])
    def assess(body: AssessRequest):
        started = time.perf_counter()
        image = load_image(image_source, body.image_reference, body.image_base64, body.media_type,
                           settings.max_image_bytes)
        try:
            result = provider.assess(image, body.media_type, body.context)
        except ProviderError as exc:
            logger.warning("Assessment failed: %s", exc.code, extra={
                "inspection_id": body.inspection_id, "provider": provider.name, "error_code": exc.code})
            raise
        a = result.assessment
        response = AssessResponse(
            inspection_id=body.inspection_id,
            severity=a.severity,
            observations=a.observations,
            recommended_action=a.recommended_action,
            explanation=a.explanation,
            assessment_confidence=a.assessment_confidence,
            requires_human_review=requires_human_review(a),
            model=result.model,
            provider=result.provider,
            simulated=result.simulated,
        )
        logger.info("Assessment %s", a.severity, extra={
            "inspection_id": body.inspection_id, "provider": result.provider, "model": result.model,
            "duration_ms": round((time.perf_counter() - started) * 1000, 1)})
        return response

    return app
