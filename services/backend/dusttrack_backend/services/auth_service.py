"""Local development authentication adapter.

Issues short-lived HS256 tokens for users stored in the local database.
NOT production-secure: see core/security.py. ``cognito_auth.CognitoAuthService``
implements the same ``authenticate`` / ``resolve_token`` interface for EKS.
"""

import logging
import secrets

import jwt

from ..core.config import Settings
from ..core.errors import AppError
from ..core.security import create_token, decode_token, verify_password
from ..models.domain import User
from ..repositories.base import UserRepository

logger = logging.getLogger(__name__)


class LocalAuthService:
    def __init__(self, settings: Settings, users: UserRepository):
        self.users = users
        self.ttl = settings.token_ttl_minutes
        if settings.auth_secret:
            self.secret = settings.auth_secret
        else:
            self.secret = secrets.token_urlsafe(48)
            logger.warning("AUTH_SECRET not set: using a random per-process secret; sessions end on restart")

    def authenticate(self, username: str, password: str) -> tuple[User, str, object]:
        user = self.users.get_by_username(username)
        if not user or not verify_password(password, user.password_hash):
            # Same message for unknown user and wrong password.
            raise AppError(401, "INVALID_CREDENTIALS", "Invalid username or password")
        token, expires_at = create_token(self.secret, user.id, user.role.value, self.ttl)
        logger.info("User %s signed in", user.username)
        return user, token, expires_at

    def resolve_token(self, token: str) -> User:
        try:
            claims = decode_token(self.secret, token)
        except jwt.ExpiredSignatureError:
            raise AppError(401, "TOKEN_EXPIRED", "Session expired, please sign in again")
        except jwt.PyJWTError:
            raise AppError(401, "INVALID_TOKEN", "Invalid authentication token")
        user = self.users.get(claims["sub"])
        if not user:
            raise AppError(401, "INVALID_TOKEN", "User no longer exists")
        return user
