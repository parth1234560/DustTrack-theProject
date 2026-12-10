"""FastAPI dependencies: container access, authentication and role checks."""

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ..models.domain import Role, User
from .container import Container
from .errors import AppError

_bearer = HTTPBearer(auto_error=False)


def get_container(request: Request) -> Container:
    return request.app.state.container


def current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    container: Container = Depends(get_container),
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AppError(401, "UNAUTHENTICATED", "Missing bearer token")
    return container.auth.resolve_token(credentials.credentials)


def require_role(*roles: Role):
    def _check(user: User = Depends(current_user)) -> User:
        if user.role not in roles:
            raise AppError(403, "FORBIDDEN", "Your role is not allowed to perform this action")
        return user

    return _check


require_any_user = require_role(Role.INSPECTOR, Role.SUPERVISOR)
require_inspector = require_role(Role.INSPECTOR)
require_supervisor = require_role(Role.SUPERVISOR)
