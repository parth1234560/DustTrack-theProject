"""Health and authentication routes."""

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from .. import __version__
from ..core.container import Container
from ..core.deps import current_user, get_container
from ..models.domain import User
from ..schemas.api import ErrorResponse, HealthResponse, LoginRequest, LoginResponse, UserOut

router = APIRouter()


@router.get("/health", response_model=HealthResponse, tags=["health"],
            summary="Liveness/readiness: process up and database reachable")
def health(container: Container = Depends(get_container)):
    checks = {}
    try:
        container.db.ping()
        checks["database"] = "ok"
    except Exception:
        checks["database"] = "error"
    # The AI service is reported but does not make the backend unhealthy:
    # inspections can still be created and are retried when the AI is back.
    checks["ai_service"] = "ok" if container.ai_client.health() else "unreachable"
    status = "ok" if checks["database"] == "ok" else "degraded"
    body = HealthResponse(status=status, service=container.settings.service_name, version=__version__, checks=checks)
    return JSONResponse(status_code=200 if status == "ok" else 503, content=body.model_dump())


@router.post("/auth/login", response_model=LoginResponse, tags=["auth"],
             responses={401: {"model": ErrorResponse}},
             summary="Sign in (local adapter, or Amazon Cognito when AUTH_MODE=cognito)")
def login(body: LoginRequest, container: Container = Depends(get_container)):
    user, token, expires_at = container.auth.authenticate(body.username, body.password)
    return LoginResponse(
        access_token=token,
        expires_at=expires_at,
        user=UserOut(id=user.id, username=user.username, display_name=user.display_name, role=user.role),
        auth_mode=container.settings.auth_mode,
    )


@router.get("/auth/me", response_model=UserOut, tags=["auth"])
def me(user: User = Depends(current_user)):
    return UserOut(id=user.id, username=user.username, display_name=user.display_name, role=user.role)
