"""Token validation under clock skew (regression for intermittent INVALID_TOKEN after login).

Root cause: PyJWT rejects a token whose "iat" is later than "now" (leeway 0 by
default). The Docker Desktop VM clock was measured stepping back ~3 s, so a
token issued just before the step was rejected by the very next request.
These tests pin the clock instead of relying on a real clock jump.
"""

from datetime import datetime, timedelta, timezone

import jwt
import pytest

from conftest import INSPECTOR_PW, login
from dusttrack_backend.core.security import CLOCK_SKEW_LEEWAY_SECONDS, decode_token

SECRET = "test-secret-not-for-production-0123456789"


def _token(iat_offset=0.0, exp_offset=3600.0, secret=SECRET):
    now = datetime.now(timezone.utc)
    payload = {"sub": "USR-INSPECTOR-1", "role": "inspector", "iss": "dusttrack-local",
               "iat": now + timedelta(seconds=iat_offset), "exp": now + timedelta(seconds=exp_offset)}
    return jwt.encode(payload, secret, algorithm="HS256")


def test_token_issued_seconds_ahead_of_clock_is_accepted():
    # Same situation as the flaky failure: the clock stepped back ~3 s after issuing.
    assert decode_token(SECRET, _token(iat_offset=3.1))["sub"] == "USR-INSPECTOR-1"


def test_token_issued_far_in_future_is_still_rejected():
    with pytest.raises(jwt.ImmatureSignatureError):
        decode_token(SECRET, _token(iat_offset=CLOCK_SKEW_LEEWAY_SECONDS + 60))


def test_expired_token_beyond_leeway_is_rejected():
    with pytest.raises(jwt.ExpiredSignatureError):
        decode_token(SECRET, _token(iat_offset=-7200, exp_offset=-(CLOCK_SKEW_LEEWAY_SECONDS + 60)))


def test_tampered_token_is_rejected():
    with pytest.raises(jwt.InvalidSignatureError):
        decode_token(SECRET, _token(secret="another-secret-0123456789-0123456789"))


def test_me_succeeds_when_clock_steps_back_after_login(client, monkeypatch):
    headers = login(client, "inspector1", INSPECTOR_PW)
    real_datetime = jwt.api_jwt.datetime

    class SteppedBackClock(real_datetime):
        @classmethod
        def now(cls, tz=None):
            return real_datetime.now(tz) - timedelta(seconds=3)  # measured VM clock step

    monkeypatch.setattr(jwt.api_jwt, "datetime", SteppedBackClock)
    response = client.get("/api/auth/me", headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["username"] == "inspector1"
