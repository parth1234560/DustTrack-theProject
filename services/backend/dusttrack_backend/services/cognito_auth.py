"""Amazon Cognito authentication adapter (AUTH_MODE=cognito, used on EKS).

Same interface as ``LocalAuthService``:

* ``authenticate`` signs the user in against the Cognito user pool
  (``InitiateAuth`` with ``USER_PASSWORD_AUTH`` on a public app client, so no
  AWS credentials are needed) and returns Cognito's ID token.
* ``resolve_token`` verifies a Cognito ID token on every request: RS256
  signature against the user pool's public keys (JWKS, cached), issuer,
  audience (app client id), ``token_use == "id"`` and expiry. The role comes
  from the ``cognito:groups`` claim (group ``supervisor`` or ``inspector``).

Cognito is the source of truth for users and passwords. A row is kept in the
local ``users`` table (id = Cognito ``sub``) only because inspections and
uploads reference users by id; it carries no password.
"""

import logging
from datetime import datetime, timedelta, timezone

import httpx
import jwt

from ..core.config import Settings
from ..core.errors import AppError
from ..core.security import CLOCK_SKEW_LEEWAY_SECONDS
from ..models.domain import Role, User
from ..repositories.base import UserRepository

logger = logging.getLogger(__name__)

# Stored instead of a password hash: verify_password() never accepts it.
NO_LOCAL_PASSWORD = "!cognito"

# Cognito error types that mean "wrong username or password" (or a disabled user).
_CREDENTIAL_ERRORS = {"NotAuthorizedException", "UserNotFoundException", "PasswordResetRequiredException",
                      "UserNotConfirmedException"}


class CognitoAuthService:
    def __init__(self, settings: Settings, users: UserRepository, *,
                 http: httpx.Client | None = None, jwks_client: jwt.PyJWKClient | None = None):
        if not (settings.cognito_user_pool_id and settings.cognito_client_id):
            raise ValueError("AUTH_MODE=cognito needs COGNITO_USER_POOL_ID and COGNITO_CLIENT_ID")
        self.users = users
        self.client_id = settings.cognito_client_id
        pool_id = settings.cognito_user_pool_id
        # A user pool id is "<region>_<id>", e.g. "ap-south-1_AbC123".
        self.region = settings.cognito_region or pool_id.split("_", 1)[0]
        self.endpoint = f"https://cognito-idp.{self.region}.amazonaws.com/"
        self.issuer = f"https://cognito-idp.{self.region}.amazonaws.com/{pool_id}"
        self.http = http or httpx.Client(timeout=10.0)
        self.jwks = jwks_client or jwt.PyJWKClient(f"{self.issuer}/.well-known/jwks.json",
                                                   cache_keys=True, lifespan=3600, timeout=10)

    # ---- sign-in ----
    def authenticate(self, username: str, password: str) -> tuple[User, str, object]:
        try:
            response = self.http.post(
                self.endpoint,
                headers={"Content-Type": "application/x-amz-json-1.1",
                         "X-Amz-Target": "AWSCognitoIdentityProviderService.InitiateAuth"},
                json={"AuthFlow": "USER_PASSWORD_AUTH", "ClientId": self.client_id,
                      "AuthParameters": {"USERNAME": username, "PASSWORD": password}},
            )
        except httpx.HTTPError as exc:
            logger.error("Cognito unreachable: %s", type(exc).__name__)
            raise AppError(503, "AUTH_UNAVAILABLE", "Sign-in service is unavailable, try again shortly")

        body = _json(response)
        if response.status_code != 200:
            error_type = str(body.get("__type", "")).rsplit("#", 1)[-1]
            if error_type in _CREDENTIAL_ERRORS:
                # Same message for unknown user and wrong password.
                raise AppError(401, "INVALID_CREDENTIALS", "Invalid username or password")
            logger.error("Cognito InitiateAuth failed: HTTP %s %s", response.status_code, error_type or "-")
            raise AppError(503, "AUTH_UNAVAILABLE", "Sign-in service is unavailable, try again shortly")

        if body.get("ChallengeName"):
            # e.g. NEW_PASSWORD_REQUIRED for a user created with a temporary password.
            raise AppError(401, "PASSWORD_CHANGE_REQUIRED",
                           f"Cognito requires the '{body['ChallengeName']}' step; ask an administrator to set a permanent password")

        result = body.get("AuthenticationResult") or {}
        token = result.get("IdToken")
        if not token:
            raise AppError(503, "AUTH_UNAVAILABLE", "Sign-in service returned no token")
        user = self.resolve_token(token)
        expires_at = datetime.now(timezone.utc) + timedelta(seconds=int(result.get("ExpiresIn", 3600)))
        logger.info("User %s signed in (cognito)", user.username)
        return user, token, expires_at

    # ---- every request ----
    def resolve_token(self, token: str) -> User:
        try:
            signing_key = self.jwks.get_signing_key_from_jwt(token)
            claims = jwt.decode(token, signing_key.key, algorithms=["RS256"], audience=self.client_id,
                                issuer=self.issuer, leeway=CLOCK_SKEW_LEEWAY_SECONDS,
                                options={"require": ["exp", "iat", "sub", "aud", "iss"]})
        except jwt.ExpiredSignatureError:
            raise AppError(401, "TOKEN_EXPIRED", "Session expired, please sign in again")
        except jwt.PyJWKClientConnectionError:
            logger.error("Cognito JWKS unreachable")
            raise AppError(503, "AUTH_UNAVAILABLE", "Sign-in service is unavailable, try again shortly")
        except jwt.PyJWTError:
            raise AppError(401, "INVALID_TOKEN", "Invalid authentication token")
        if claims.get("token_use") != "id":
            raise AppError(401, "INVALID_TOKEN", "Invalid authentication token")

        groups = claims.get("cognito:groups") or []
        if Role.SUPERVISOR.value in groups:
            role = Role.SUPERVISOR
        elif Role.INSPECTOR.value in groups:
            role = Role.INSPECTOR
        else:
            raise AppError(403, "FORBIDDEN", "Your account has no DustTrack role (Cognito group)")

        username = claims.get("cognito:username") or claims["sub"]
        user = User(claims["sub"], username, claims.get("name") or username, role, NO_LOCAL_PASSWORD)
        self._remember(user)
        return user

    def _remember(self, user: User) -> None:
        """Keep the local users row in step with Cognito (role or name may change there)."""
        existing = self.users.get(user.id)
        if existing and (existing.username, existing.display_name, existing.role) == \
                (user.username, user.display_name, user.role):
            return
        clash = self.users.get_by_username(user.username)
        if clash and clash.id != user.id:
            # A user of the same name from the local adapter (seeded before the
            # switch to Cognito). Rename it so its inspections stay attached.
            self.users.upsert(User(clash.id, f"{clash.username}.local-{clash.id}", clash.display_name,
                                   clash.role, NO_LOCAL_PASSWORD))
            logger.info("Renamed pre-Cognito local user %s", clash.id)
        self.users.upsert(user)


def _json(response: httpx.Response) -> dict:
    try:
        data = response.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}
