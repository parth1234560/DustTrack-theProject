"""SQLite implementations of the repository interfaces (local development).

A new connection is opened per operation, so the repositories are safe to use
from FastAPI's thread pool and from background tasks. WAL mode lets readers
proceed while a write is in progress.
"""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from ..models.domain import (
    AIAssessment,
    Inspection,
    InspectionStatus,
    Review,
    RoadCategory,
    Role,
    Segment,
    Severity,
    Upload,
    UploadStatus,
    User,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('inspector', 'supervisor')),
    password_hash TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS segments (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    ward TEXT NOT NULL,
    road_category TEXT NOT NULL,
    length_km REAL NOT NULL,
    latitude REAL NOT NULL,
    longitude REAL NOT NULL,
    coordinates TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS uploads (
    id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL REFERENCES users(id),
    content_type TEXT NOT NULL,
    image_key TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    size_bytes INTEGER,
    sha256 TEXT
);

CREATE TABLE IF NOT EXISTS inspections (
    id TEXT PRIMARY KEY,
    segment_id TEXT NOT NULL REFERENCES segments(id),
    inspector_id TEXT NOT NULL REFERENCES users(id),
    upload_id TEXT NOT NULL UNIQUE REFERENCES uploads(id),
    image_key TEXT NOT NULL,
    image_content_type TEXT NOT NULL,
    status TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    inspector_dust_rating INTEGER,
    latitude REAL,
    longitude REAL,
    attempts INTEGER NOT NULL DEFAULT 0,
    failure_code TEXT,
    failure_reason TEXT,
    ai_severity TEXT,
    ai_assessment TEXT,
    review_severity TEXT,
    review TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_inspections_status ON inspections(status);
CREATE INDEX IF NOT EXISTS idx_inspections_segment ON inspections(segment_id);
CREATE INDEX IF NOT EXISTS idx_inspections_inspector ON inspections(inspector_id);
"""


def _iso(value: datetime | None) -> str | None:
    return value.astimezone(timezone.utc).isoformat() if value else None


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


class Database:
    def __init__(self, path: str):
        self.path = path
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def initialize(self) -> None:
        with self.connect() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(SCHEMA)

    def ping(self) -> bool:
        with self.connect() as conn:
            conn.execute("SELECT 1").fetchone()
        return True


class SqliteUserRepository:
    def __init__(self, db: Database):
        self.db = db

    @staticmethod
    def _row(row) -> User | None:
        if not row:
            return None
        return User(row["id"], row["username"], row["display_name"], Role(row["role"]), row["password_hash"])

    def get_by_username(self, username: str) -> User | None:
        with self.db.connect() as conn:
            return self._row(conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone())

    def get(self, user_id: str) -> User | None:
        with self.db.connect() as conn:
            return self._row(conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone())

    def upsert(self, user: User) -> None:
        with self.db.connect() as conn:
            conn.execute(
                """INSERT INTO users (id, username, display_name, role, password_hash) VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET username=excluded.username, display_name=excluded.display_name,
                   role=excluded.role, password_hash=excluded.password_hash""",
                (user.id, user.username, user.display_name, user.role.value, user.password_hash),
            )


class SqliteSegmentRepository:
    def __init__(self, db: Database):
        self.db = db

    @staticmethod
    def _row(row) -> Segment | None:
        if not row:
            return None
        return Segment(
            id=row["id"],
            name=row["name"],
            ward=row["ward"],
            road_category=RoadCategory(row["road_category"]),
            length_km=row["length_km"],
            latitude=row["latitude"],
            longitude=row["longitude"],
            coordinates=json.loads(row["coordinates"]),
            description=row["description"],
        )

    def list(self) -> list[Segment]:
        with self.db.connect() as conn:
            return [self._row(r) for r in conn.execute("SELECT * FROM segments ORDER BY id").fetchall()]

    def get(self, segment_id: str) -> Segment | None:
        with self.db.connect() as conn:
            return self._row(conn.execute("SELECT * FROM segments WHERE id = ?", (segment_id,)).fetchone())

    def upsert(self, s: Segment) -> None:
        with self.db.connect() as conn:
            conn.execute(
                """INSERT INTO segments (id, name, ward, road_category, length_km, latitude, longitude, coordinates, description)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET name=excluded.name, ward=excluded.ward,
                   road_category=excluded.road_category, length_km=excluded.length_km, latitude=excluded.latitude,
                   longitude=excluded.longitude, coordinates=excluded.coordinates, description=excluded.description""",
                (s.id, s.name, s.ward, s.road_category.value, s.length_km, s.latitude, s.longitude,
                 json.dumps(s.coordinates), s.description),
            )

    def count(self) -> int:
        with self.db.connect() as conn:
            return conn.execute("SELECT COUNT(*) FROM segments").fetchone()[0]


class SqliteUploadRepository:
    def __init__(self, db: Database):
        self.db = db

    @staticmethod
    def _row(row) -> Upload | None:
        if not row:
            return None
        return Upload(
            id=row["id"],
            owner_id=row["owner_id"],
            content_type=row["content_type"],
            image_key=row["image_key"],
            status=UploadStatus(row["status"]),
            created_at=_dt(row["created_at"]),
            expires_at=_dt(row["expires_at"]),
            size_bytes=row["size_bytes"],
            sha256=row["sha256"],
        )

    def create(self, u: Upload) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO uploads (id, owner_id, content_type, image_key, status, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (u.id, u.owner_id, u.content_type, u.image_key, u.status.value, _iso(u.created_at), _iso(u.expires_at)),
            )

    def get(self, upload_id: str) -> Upload | None:
        with self.db.connect() as conn:
            return self._row(conn.execute("SELECT * FROM uploads WHERE id = ?", (upload_id,)).fetchone())

    def mark_uploaded(self, upload_id: str, size_bytes: int, sha256: str) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE uploads SET status = ?, size_bytes = ?, sha256 = ? WHERE id = ?",
                (UploadStatus.UPLOADED.value, size_bytes, sha256, upload_id),
            )

    def consume(self, upload_id: str) -> bool:
        with self.db.connect() as conn:
            cur = conn.execute(
                "UPDATE uploads SET status = ? WHERE id = ? AND status = ?",
                (UploadStatus.CONSUMED.value, upload_id, UploadStatus.UPLOADED.value),
            )
            return cur.rowcount == 1


class SqliteInspectionRepository:
    def __init__(self, db: Database):
        self.db = db

    @staticmethod
    def _row(row) -> Inspection | None:
        if not row:
            return None
        assessment = None
        if row["ai_assessment"]:
            data = json.loads(row["ai_assessment"])
            assessment = AIAssessment(
                severity=Severity(data["severity"]),
                observations=data["observations"],
                recommended_action=data["recommended_action"],
                assessment_confidence=data["assessment_confidence"],
                requires_human_review=data["requires_human_review"],
                model=data["model"],
                provider=data["provider"],
                simulated=data["simulated"],
                assessed_at=_dt(data["assessed_at"]),
                explanation=data.get("explanation", ""),  # absent in records stored before it existed
            )
        review = None
        if row["review"]:
            data = json.loads(row["review"])
            review = Review(Severity(data["severity"]), data["notes"], data["reviewer_id"], _dt(data["reviewed_at"]))
        return Inspection(
            id=row["id"],
            segment_id=row["segment_id"],
            inspector_id=row["inspector_id"],
            upload_id=row["upload_id"],
            image_key=row["image_key"],
            image_content_type=row["image_content_type"],
            status=InspectionStatus(row["status"]),
            created_at=_dt(row["created_at"]),
            updated_at=_dt(row["updated_at"]),
            notes=row["notes"],
            inspector_dust_rating=row["inspector_dust_rating"],
            latitude=row["latitude"],
            longitude=row["longitude"],
            attempts=row["attempts"],
            failure_code=row["failure_code"],
            failure_reason=row["failure_reason"],
            assessment=assessment,
            review=review,
        )

    @staticmethod
    def _values(i: Inspection) -> dict:
        assessment = None
        if i.assessment:
            a = i.assessment
            assessment = json.dumps({
                "severity": a.severity.value,
                "observations": a.observations,
                "recommended_action": a.recommended_action,
                "assessment_confidence": a.assessment_confidence,
                "requires_human_review": a.requires_human_review,
                "model": a.model,
                "provider": a.provider,
                "simulated": a.simulated,
                "assessed_at": _iso(a.assessed_at),
                "explanation": a.explanation,
            })
        review = None
        if i.review:
            review = json.dumps({
                "severity": i.review.severity.value,
                "notes": i.review.notes,
                "reviewer_id": i.review.reviewer_id,
                "reviewed_at": _iso(i.review.reviewed_at),
            })
        return {
            "id": i.id,
            "segment_id": i.segment_id,
            "inspector_id": i.inspector_id,
            "upload_id": i.upload_id,
            "image_key": i.image_key,
            "image_content_type": i.image_content_type,
            "status": i.status.value,
            "notes": i.notes,
            "inspector_dust_rating": i.inspector_dust_rating,
            "latitude": i.latitude,
            "longitude": i.longitude,
            "attempts": i.attempts,
            "failure_code": i.failure_code,
            "failure_reason": i.failure_reason,
            "ai_severity": i.assessment.severity.value if i.assessment else None,
            "ai_assessment": assessment,
            "review_severity": i.review.severity.value if i.review else None,
            "review": review,
            "created_at": _iso(i.created_at),
            "updated_at": _iso(i.updated_at),
        }

    def create(self, inspection: Inspection) -> None:
        values = self._values(inspection)
        columns = ", ".join(values)
        placeholders = ", ".join(f":{key}" for key in values)
        with self.db.connect() as conn:
            conn.execute(f"INSERT INTO inspections ({columns}) VALUES ({placeholders})", values)

    def save(self, inspection: Inspection) -> None:
        values = self._values(inspection)
        assignments = ", ".join(f"{key} = :{key}" for key in values if key != "id")
        with self.db.connect() as conn:
            conn.execute(f"UPDATE inspections SET {assignments} WHERE id = :id", values)

    def get(self, inspection_id: str) -> Inspection | None:
        with self.db.connect() as conn:
            return self._row(conn.execute("SELECT * FROM inspections WHERE id = ?", (inspection_id,)).fetchone())

    def transition(self, inspection_id: str, from_statuses: set[InspectionStatus], to_status: InspectionStatus) -> bool:
        statuses = [s.value for s in from_statuses]
        placeholders = ", ".join("?" for _ in statuses)
        with self.db.connect() as conn:
            cur = conn.execute(
                f"UPDATE inspections SET status = ?, updated_at = ? WHERE id = ? AND status IN ({placeholders})",
                (to_status.value, _iso(datetime.now(timezone.utc)), inspection_id, *statuses),
            )
            return cur.rowcount == 1

    def list(self, *, inspector_id=None, segment_id=None, status=None, severity=None) -> list[Inspection]:
        clauses, params = [], []
        if inspector_id:
            clauses.append("inspector_id = ?")
            params.append(inspector_id)
        if segment_id:
            clauses.append("segment_id = ?")
            params.append(segment_id)
        if status:
            clauses.append("status = ?")
            params.append(status.value)
        if severity:
            # Effective severity: a supervisor review overrides the AI assessment.
            clauses.append("COALESCE(review_severity, ai_severity) = ?")
            params.append(severity.value)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.db.connect() as conn:
            rows = conn.execute(f"SELECT * FROM inspections {where} ORDER BY created_at DESC", params).fetchall()
            return [self._row(r) for r in rows]

    def list_stale(self, statuses: set[InspectionStatus], older_than: datetime) -> list[Inspection]:
        values = [s.value for s in statuses]
        placeholders = ", ".join("?" for _ in values)
        with self.db.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM inspections WHERE status IN ({placeholders}) AND updated_at < ?",
                (*values, _iso(older_than)),
            ).fetchall()
            return [self._row(r) for r in rows]
