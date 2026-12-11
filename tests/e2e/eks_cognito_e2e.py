"""Live end-to-end test of DustTrack on EKS with Cognito sign-in.

    DUSTTRACK_INSPECTOR_PASSWORD=... DUSTTRACK_SUPERVISOR_PASSWORD=... \
      python tests/e2e/eks_cognito_e2e.py https://<alb-hostname> path/to/photo.jpg

Checks authentication (Cognito RS256 ID tokens), rejection of bad credentials and
tokens, role-based authorization, upload -> AI assessment -> deterministic priority,
and the supervisor review. Never prints passwords or tokens. Exit code 1 if any check fails.
"""
import base64
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.request

BASE = sys.argv[1].rstrip("/")
PHOTO = sys.argv[2]
CTX = ssl._create_unverified_context()  # self-signed ALB certificate (no domain); traffic is still TLS
PW = {"inspector1": os.environ["DUSTTRACK_INSPECTOR_PASSWORD"], "supervisor1": os.environ["DUSTTRACK_SUPERVISOR_PASSWORD"]}
failures = 0


def call(method, path, body=None, token=None, raw=None, ctype="application/json"):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(BASE + path, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", ctype)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, context=CTX, timeout=60) as r:
            body = r.read()
            return r.status, (json.loads(body) if body[:1] in (b"{", b"[") else {"_bytes": len(body)})
    except urllib.error.HTTPError as e:
        body = e.read()
        return e.code, (json.loads(body) if body[:1] == b"{" else {})


def ok(label, cond, detail=""):
    global failures
    failures += 0 if cond else 1
    print(f"{time.strftime('%H:%M:%SZ', time.gmtime())} [{'PASS' if cond else 'FAIL'}] {label} {detail}", flush=True)
    return cond


def jwt_part(token, i):
    return json.loads(base64.urlsafe_b64decode(token.split(".")[i] + "==")) if token else {}


print(f"# DustTrack live E2E against {BASE} ({time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())})")
s, b = call("GET", "/healthz")
ok("frontend reachable through ALB (/healthz)", s == 200, f"-> {s}")
s, b = call("GET", "/")
ok("frontend serves the React app (/)", s == 200, f"-> {s}")
s, b = call("GET", "/api/health")
ok("Nginx proxies /api to the backend (/api/health)", s == 200, f"-> {s} {json.dumps(b)[:160]}")

tokens = {}
for user in ("inspector1", "supervisor1"):
    s, b = call("POST", "/api/auth/login", {"username": user, "password": PW[user]})
    ok(f"login {user} via Cognito", s == 200 and b.get("auth_mode") == "cognito",
       f"-> {s}, auth_mode={b.get('auth_mode')}, role={b.get('user', {}).get('role')}")
    tok = b.get("access_token", "")
    hdr, claims = jwt_part(tok, 0), jwt_part(tok, 1)
    ok("  token is a Cognito RS256 ID token", hdr.get("alg") == "RS256" and claims.get("token_use") == "id"
       and claims.get("iss", "").startswith("https://cognito-idp.ap-south-1.amazonaws.com/"),
       f"(alg={hdr.get('alg')}, token_use={claims.get('token_use')}, groups={claims.get('cognito:groups')})")
    s, me = call("GET", "/api/auth/me", token=tok)
    ok("  /api/auth/me accepts the token", s == 200 and me.get("username") == user, f"-> {s} role={me.get('role')}")
    tokens[user] = tok

s, b = call("POST", "/api/auth/login", {"username": "inspector1", "password": "Wrong-Password-123!"})
ok("wrong password rejected", s == 401, f"-> {s} {b.get('error', {}).get('code')}")
s, _ = call("GET", "/api/auth/me")
ok("request without token rejected", s == 401, f"-> {s}")
s, _ = call("GET", "/api/auth/me", token=tokens["inspector1"][:-4] + "AAAA")
ok("tampered token rejected (signature check)", s == 401, f"-> {s}")
s, _ = call("POST", "/api/inspections/upload-url", {"content_type": "image/jpeg"}, token=tokens["supervisor1"])
ok("supervisor cannot upload (role from Cognito group)", s == 403, f"-> {s}")

s, slot = call("POST", "/api/inspections/upload-url", {"content_type": "image/jpeg"}, token=tokens["inspector1"])
ok("inspector gets an upload slot", s == 201, f"-> {s}")
with open(PHOTO, "rb") as f:
    photo = f.read()
s, up = call("PUT", "/api" + slot["upload_url"], raw=photo, token=tokens["inspector1"], ctype="image/jpeg")
ok("photo uploaded and stored (EFS)", s == 200, f"-> {s} {len(photo)} bytes")
s, insp = call("POST", "/api/inspections", {"segment_id": "SEG-001", "upload_id": slot["upload_id"],
                                            "notes": "live E2E on EKS"}, token=tokens["inspector1"])
ok("inspection created (queued for AI)", s == 202, f"-> {s} id={insp.get('id')} status={insp.get('status')}")
s, img = call("GET", f"/api/inspections/{insp['id']}/image", token=tokens["inspector1"])
ok("stored photo readable back", s == 200 and img.get("_bytes") == len(photo), f"-> {s} {img.get('_bytes')} bytes")

start = time.time()
cur = insp
while time.time() - start < 420:
    s, cur = call("GET", f"/api/inspections/{insp['id']}", token=tokens["inspector1"])
    if cur.get("status") in ("COMPLETED", "FAILED"):
        break
    time.sleep(10)
a = cur.get("assessment") or {}
ok("AI assessment completed (Ollama on EKS)", cur.get("status") == "COMPLETED",
   f"in {time.time() - start:.0f}s: status={cur.get('status')} severity={a.get('severity')} "
   f"provider={a.get('provider')} model={a.get('model_id') or a.get('model')} failure={cur.get('failure_code')}")
p = cur.get("priority") or {}
ok("deterministic priority score 0-100", isinstance(p.get("score"), int) and 0 <= p["score"] <= 100,
   f"score={p.get('score')} category={p.get('category')} basis={p.get('basis')}")

s, lst = call("GET", "/api/inspections", token=tokens["supervisor1"])
ok("supervisor sees the inspection", s == 200 and insp["id"] in json.dumps(lst), f"-> {s}")
s, _ = call("POST", f"/api/inspections/{insp['id']}/review", {"severity": "HIGH", "notes": "e2e"}, token=tokens["inspector1"])
ok("inspector cannot review (supervisor only)", s == 403, f"-> {s}")
if cur.get("status") == "COMPLETED":
    s, rev = call("POST", f"/api/inspections/{insp['id']}/review",
                  {"severity": a.get("severity") or "MEDIUM", "notes": "confirmed in live E2E"}, token=tokens["supervisor1"])
    ok("supervisor reviews the result", s == 200 and rev.get("review") is not None,
       f"-> {s} status={rev.get('status')} effective_severity={rev.get('effective_severity')}")

print(f"\n{'ALL CHECKS PASSED' if failures == 0 else f'{failures} CHECK(S) FAILED'}")
sys.exit(1 if failures else 0)
