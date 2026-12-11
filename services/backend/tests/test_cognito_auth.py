"""Cognito adapter (AUTH_MODE=cognito): sign-in via InitiateAuth and ID-token checks.

No network: Cognito's InitiateAuth endpoint is an httpx.MockTransport and the
user pool's signing key is an RSA key generated per test run.
"""

import json
from datetime import datetime, timedelta, timezone

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from dusttrack_backend.core.config import Settings
from dusttrack_backend.main import create_app
from dusttrack_backend.models.domain import Role, User
from dusttrack_backend.services.cognito_auth import CognitoAuthService

POOL_ID = "ap-south-1_TestPool1"
CLIENT_ID = "testclientid123"
ISSUER = f"https://cognito-idp.ap-south-1.amazonaws.com/{POOL_ID}"
PASSWORDS = {"inspector1": "Insp3ctor!pass", "supervisor1": "Sup3rvisor!pass"}
GROUPS = {"inspector1": ["inspector"], "supervisor1": ["supervisor"], "nogroup": []}
SUBS = {"inspector1": "11111111-aaaa", "supervisor1": "22222222-bbbb", "nogroup": "33333333-cccc"}

_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def id_token(username="inspector1", *, key=_KEY, aud=CLIENT_ID, iss=ISSUER, token_use="id", exp_offset=3600):
    now = datetime.now(timezone.utc)
    claims = {"sub": SUBS[username], "aud": aud, "iss": iss, "token_use": token_use,
              "cognito:username": username, "cognito:groups": GROUPS[username], "name": f"Demo {username}",
              "iat": now, "exp": now + timedelta(seconds=exp_offset)}
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "test-kid"})


class FakeJWKS:
    """Stands in for jwt.PyJWKClient: always returns the pool's public key."""

    def get_signing_key_from_jwt(self, token):
        return type("Key", (), {"key": _KEY.public_key()})()


class FakeCognito:
    def __init__(self):
        self.requests = []
        self.down = False
        self.challenge = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.down:
            raise httpx.ConnectError("unreachable", request=request)
        body = json.loads(request.content)
        params = body["AuthParameters"]
        assert request.headers["X-Amz-Target"] == "AWSCognitoIdentityProviderService.InitiateAuth"
        assert body["AuthFlow"] == "USER_PASSWORD_AUTH" and body["ClientId"] == CLIENT_ID
        if PASSWORDS.get(params["USERNAME"]) != params["PASSWORD"]:
            return httpx.Response(400, json={"__type": "NotAuthorizedException",
                                             "message": "Incorrect username or password."})
        if self.challenge:
            return httpx.Response(200, json={"ChallengeName": self.challenge, "Session": "x"})
        return httpx.Response(200, json={"AuthenticationResult": {
            "IdToken": id_token(params["USERNAME"]), "AccessToken": "unused", "ExpiresIn": 3600,
            "TokenType": "Bearer"}})


@pytest.fixture
def cognito():
    return FakeCognito()


@pytest.fixture
def cognito_client(tmp_path, cognito, fake_ai):
    settings = Settings(database_path=str(tmp_path / "db" / "test.db"), upload_dir=str(tmp_path / "uploads"),
                        auth_mode="cognito", cognito_user_pool_id=POOL_ID, cognito_client_id=CLIENT_ID,
                        max_upload_bytes=200_000, log_level="WARNING")
    app = create_app(settings, ai_client=fake_ai)
    with TestClient(app) as client:
        container = client.app.state.container
        container.auth = CognitoAuthService(settings, container.users,
                                            http=httpx.Client(transport=httpx.MockTransport(cognito.handler)),
                                            jwks_client=FakeJWKS())
        yield client


def _login(client, username, password):
    return client.post("/api/auth/login", json={"username": username, "password": password})


def test_login_returns_cognito_id_token_and_role_from_group(cognito_client):
    response = _login(cognito_client, "supervisor1", PASSWORDS["supervisor1"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["auth_mode"] == "cognito"
    assert body["user"]["role"] == "supervisor" and body["user"]["id"] == SUBS["supervisor1"]
    me = cognito_client.get("/api/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200 and me.json()["username"] == "supervisor1"


def test_wrong_password_is_401_with_generic_message(cognito_client):
    response = _login(cognito_client, "inspector1", "wrong")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_CREDENTIALS"


def test_cognito_unreachable_is_503(cognito_client, cognito):
    cognito.down = True
    response = _login(cognito_client, "inspector1", PASSWORDS["inspector1"])
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "AUTH_UNAVAILABLE"


def test_new_password_challenge_is_reported(cognito_client, cognito):
    cognito.challenge = "NEW_PASSWORD_REQUIRED"
    response = _login(cognito_client, "inspector1", PASSWORDS["inspector1"])
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "PASSWORD_CHANGE_REQUIRED"


@pytest.mark.parametrize("token", [
    id_token(key=_OTHER_KEY),                     # not signed by the user pool
    id_token(aud="another-client"),               # token for a different app client
    id_token(iss="https://cognito-idp.ap-south-1.amazonaws.com/ap-south-1_Other"),
    id_token(token_use="access"),                 # access token, not an ID token
    jwt.encode({"sub": "x"}, "local-style-hs256-secret-0123456789abcdef", algorithm="HS256"),  # local-style HS256 token
], ids=["foreign-key", "wrong-audience", "wrong-issuer", "access-token", "hs256"])
def test_untrusted_tokens_are_rejected(cognito_client, token):
    response = cognito_client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_TOKEN"


def test_expired_token_is_rejected(cognito_client):
    response = cognito_client.get("/api/auth/me", headers={"Authorization": f"Bearer {id_token(exp_offset=-120)}"})
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "TOKEN_EXPIRED"


def test_user_without_group_is_forbidden(cognito_client):
    response = cognito_client.get("/api/auth/me", headers={"Authorization": f"Bearer {id_token('nogroup')}"})
    assert response.status_code == 403


def test_role_checks_use_the_cognito_group(cognito_client):
    inspector = {"Authorization": f"Bearer {id_token('inspector1')}"}
    slot = cognito_client.post("/api/inspections/upload-url", json={"content_type": "image/jpeg"}, headers=inspector)
    assert slot.status_code == 201, slot.text  # inspectors may upload
    supervisor = {"Authorization": f"Bearer {id_token('supervisor1')}"}
    denied = cognito_client.post("/api/inspections/upload-url", json={"content_type": "image/jpeg"}, headers=supervisor)
    assert denied.status_code == 403


def test_no_local_demo_users_are_seeded_in_cognito_mode(cognito_client):
    users = cognito_client.app.state.container.users
    assert users.get_by_username("inspector1") is None


def test_pre_cognito_local_user_with_same_name_is_renamed(cognito_client):
    users = cognito_client.app.state.container.users
    users.upsert(User("USR-INSPECTOR-1", "inspector1", "Demo Inspector", Role.INSPECTOR, "pbkdf2_sha256$1$aa$bb"))
    me = cognito_client.get("/api/auth/me", headers={"Authorization": f"Bearer {id_token('inspector1')}"})
    assert me.status_code == 200 and me.json()["id"] == SUBS["inspector1"]
    old = users.get("USR-INSPECTOR-1")
    assert old.username.startswith("inspector1.local-") and old.password_hash == "!cognito"


def test_cognito_mode_requires_pool_settings(tmp_path):
    settings = Settings(database_path=str(tmp_path / "t.db"), upload_dir=str(tmp_path), auth_mode="cognito")
    with pytest.raises(ValueError):
        create_app(settings)


def test_local_mode_is_unchanged(client):
    assert client.post("/api/auth/login", json={"username": "inspector1", "password": "nope"}).status_code == 401

