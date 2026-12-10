"""End-to-end smoke test against the running Docker Compose stack.

Drives the same HTTP calls the browser makes, through the Nginx frontend:
frontend -> backend -> AI service -> backend persistence -> supervisor views.

Standard library only (runs on any Python 3.10+, no installs):

    python tests/e2e/smoke_test.py                       # full flow
    python tests/e2e/smoke_test.py --check INS-XXXX       # verify a record survived a restart

Environment: DUSTTRACK_URL (default http://localhost:8080),
AI_WAIT_SECONDS (default 300: CPU inference with Qwen2.5-VL via Ollama is slow),
DEMO_INSPECTOR_PASSWORD / DEMO_SUPERVISOR_PASSWORD (Compose defaults).
"""

import argparse
import json
import os
import struct
import sys
import time
import urllib.error
import urllib.request
import zlib

BASE = os.environ.get("DUSTTRACK_URL", "http://localhost:8080").rstrip("/")
INSPECTOR_PW = os.environ.get("DEMO_INSPECTOR_PASSWORD", "inspector-demo")
SUPERVISOR_PW = os.environ.get("DEMO_SUPERVISOR_PASSWORD", "supervisor-demo")
AI_WAIT_SECONDS = int(os.environ.get("AI_WAIT_SECONDS", "300"))
RESULTS = []


def call(method, path, body=None, token=None, raw=None, content_type=None):
    headers = {}
    data = None
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if raw is not None:
        data = raw
        headers["Content-Type"] = content_type
    elif body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = response.read()
            return response.status, response.headers, payload
    except urllib.error.HTTPError as err:
        return err.code, err.headers, err.read()


def as_json(payload):
    return json.loads(payload.decode())


def check(name, condition, detail=""):
    RESULTS.append((name, bool(condition)))
    print(f"  [{'PASS' if condition else 'FAIL'}] {name}{(' - ' + str(detail)) if detail and not condition else ''}")
    if not condition:
        raise SystemExit(1)


def make_png(width=64, height=48, seed=7):
    """A real, decodable PNG built with zlib (road-ish brown noise)."""
    rows = bytearray()
    value = seed
    for _ in range(height):
        rows.append(0)
        for _ in range(width):
            value = (value * 1103515245 + 12345) & 0x7FFFFFFF
            shade = 110 + value % 60
            rows += bytes((shade, shade - 15, shade - 40))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(bytes(rows))) + chunk(b"IEND", b"")


def login(username, password):
    status, _, payload = call("POST", "/api/auth/login", {"username": username, "password": password})
    check(f"login {username}", status == 200, payload[:200])
    return as_json(payload)["access_token"]


def full_flow():
    print(f"DustTrack smoke test against {BASE}")
    status, headers, payload = call("GET", "/")
    check("frontend serves the React app", status == 200 and b'<div id="root">' in payload)
    check("frontend sends security headers", headers.get("X-Frame-Options") == "DENY"
          and "default-src 'self'" in (headers.get("Content-Security-Policy") or ""))
    status, _, payload = call("GET", "/healthz")
    check("frontend /healthz", status == 200)

    status, _, payload = call("GET", "/api/health")
    health = as_json(payload)
    check("backend /api/health via proxy", status == 200 and health["status"] == "ok", health)
    check("backend reports AI service reachable", health["checks"]["ai_service"] == "ok", health)
    check("OpenAPI docs exposed", call("GET", "/api/openapi.json")[0] == 200)

    status, _, _ = call("POST", "/internal/v1/assess", {"inspection_id": "X", "image_reference": "a"})
    check("AI service NOT reachable through frontend (/internal)", status in (404, 405), status)
    status, _, _ = call("POST", "/api/internal/v1/assess", {"inspection_id": "X", "image_reference": "a"})
    check("AI service NOT reachable through /api proxy", status == 404, status)
    check("unauthenticated API call rejected", call("GET", "/api/segments")[0] == 401)

    inspector = login("inspector1", INSPECTOR_PW)
    status, _, payload = call("GET", "/api/segments", token=inspector)
    segments = as_json(payload)
    check("inspector lists road segments", status == 200 and segments["total"] >= 3, segments)
    status, _, payload = call("GET", "/api/segments/SEG-004", token=inspector)
    check("segment detail", status == 200 and as_json(payload)["road_category"] == "ARTERIAL")

    status, _, payload = call("POST", "/api/inspections/upload-url", {"content_type": "image/png"}, token=inspector)
    slot = as_json(payload)
    check("upload URL issued", status == 201 and slot["method"] == "PUT", slot)

    status, _, payload = call("PUT", "/api" + slot["upload_url"], token=inspector, raw=b"not an image at all",
                              content_type="image/png")
    check("fake image rejected by content validation", status == 415, payload)

    status, _, payload = call("POST", "/api/inspections/upload-url", {"content_type": "image/png"}, token=inspector)
    slot = as_json(payload)
    status, _, payload = call("PUT", "/api" + slot["upload_url"], token=inspector, raw=make_png(), content_type="image/png")
    check("real PNG uploaded", status == 200 and as_json(payload)["status"] == "UPLOADED", payload)

    status, _, payload = call("POST", "/api/inspections", {
        "segment_id": "SEG-004", "upload_id": slot["upload_id"], "notes": "E2E smoke test",
        "inspector_dust_rating": 2, "latitude": 28.7468, "longitude": 77.1135}, token=inspector)
    created = as_json(payload)
    check("inspection submitted (202, PENDING/PROCESSING)", status == 202 and created["status"] in
          ("PENDING", "PROCESSING", "COMPLETED"), created)
    inspection_id = created["id"]

    deadline = time.time() + AI_WAIT_SECONDS
    detail = created
    while time.time() < deadline and detail["status"] not in ("COMPLETED", "FAILED"):
        time.sleep(1)
        detail = as_json(call("GET", f"/api/inspections/{inspection_id}", token=inspector)[2])
    check("AI assessment completed", detail["status"] == "COMPLETED", detail)
    assessment = detail["assessment"]
    check("assessment schema valid", assessment["severity"] in ("LOW", "MEDIUM", "HIGH")
          and assessment["observations"] and assessment["assessment_confidence"] in ("LOW", "MEDIUM", "HIGH"))
    print(f"    provider={assessment['provider']} model={assessment['model']} simulated={assessment['simulated']} "
          f"severity={assessment['severity']}")
    check("real model result from Ollama (not simulated)", assessment["provider"] == "ollama"
          and assessment["simulated"] is False and "SIMULATED" not in assessment["disclaimer"], assessment)
    check("explanation and PM2.5 disclaimer present", bool(assessment["explanation"])
          and "PM2.5" in assessment["disclaimer"])
    check("priority calculated (0-100 with factors)", 0 <= detail["priority"]["score"] <= 100
          and len(detail["priority"]["factors"]) == 4, detail["priority"])

    status, headers, payload = call("GET", f"/api/inspections/{inspection_id}/image", token=inspector)
    check("stored photo retrievable", status == 200 and payload.startswith(b"\x89PNG"))

    supervisor = login("supervisor1", SUPERVISOR_PW)
    check("inspector cannot open supervisor dashboard",
          call("GET", "/api/dashboard/stats", token=inspector)[0] == 403)
    status, _, payload = call("GET", "/api/inspections?sort=priority", token=supervisor)
    listing = as_json(payload)
    check("supervisor sees the inspection", status == 200 and any(i["id"] == inspection_id for i in listing["items"]))
    severity = assessment["severity"]
    status, _, payload = call("GET", f"/api/inspections?severity={severity}", token=supervisor)
    check(f"severity filter ({severity})", all(i["effective_severity"] == severity for i in as_json(payload)["items"]))
    status, _, payload = call("GET", "/api/dashboard/stats", token=supervisor)
    stats = as_json(payload)
    check("dashboard stats", status == 200 and stats["total_inspections"] >= 1, stats)

    status, _, payload = call("POST", f"/api/inspections/{inspection_id}/review",
                              {"severity": "HIGH", "notes": "Confirmed on site (smoke test)"}, token=supervisor)
    reviewed = as_json(payload)
    check("supervisor review recorded", status == 200 and reviewed["priority"]["basis"] == "supervisor_review", reviewed)

    print(f"\nAll {len(RESULTS)} checks passed. Inspection: {inspection_id}")
    return inspection_id


def check_persisted(inspection_id):
    print(f"Persistence check for {inspection_id} against {BASE}")
    supervisor = login("supervisor1", SUPERVISOR_PW)
    status, _, payload = call("GET", f"/api/inspections/{inspection_id}", token=supervisor)
    detail = as_json(payload)
    check("inspection still exists after restart", status == 200, payload[:200])
    check("assessment still stored", detail["status"] == "COMPLETED" and detail["assessment"] is not None)
    check("review still stored", detail["review"] is not None)
    status, _, payload = call("GET", f"/api/inspections/{inspection_id}/image", token=supervisor)
    check("photo still stored", status == 200 and payload.startswith(b"\x89PNG"))
    print(f"\nAll {len(RESULTS)} persistence checks passed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", metavar="INSPECTION_ID")
    args = parser.parse_args()
    check_persisted(args.check) if args.check else full_flow()
    sys.exit(0)
