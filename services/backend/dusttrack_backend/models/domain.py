"""Storage-agnostic domain records.

Repositories (SQLite today, DynamoDB in Phase 2) read and write these
dataclasses; routes convert them to Pydantic response schemas.
"""

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum


class Role(str, Enum):
    INSPECTOR = "inspector"
    SUPERVISOR = "supervisor"


class InspectionStatus(str, Enum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class Severity(str, Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class RoadCategory(str, Enum):
    ARTERIAL = "ARTERIAL"
    COLLECTOR = "COLLECTOR"
    LOCAL = "LOCAL"


class UploadStatus(str, Enum):
    AWAITING_UPLOAD = "AWAITING_UPLOAD"
    UPLOADED = "UPLOADED"
    CONSUMED = "CONSUMED"


@dataclass
class User:
    id: str
    username: str
    display_name: str
    role: Role
    password_hash: str


@dataclass
class Segment:
    id: str
    name: str
    ward: str
    road_category: RoadCategory
    length_km: float
    latitude: float
    longitude: float
    coordinates: list[list[float]]
    description: str = ""


@dataclass
class Upload:
    id: str
    owner_id: str
    content_type: str
    image_key: str
    status: UploadStatus
    created_at: datetime
    expires_at: datetime
    size_bytes: int | None = None
    sha256: str | None = None


@dataclass
class AIAssessment:
    severity: Severity
    observations: list[str]
    recommended_action: str
    assessment_confidence: str
    requires_human_review: bool
    model: str
    provider: str
    simulated: bool
    assessed_at: datetime
    explanation: str = ""


@dataclass
class Review:
    severity: Severity
    notes: str
    reviewer_id: str
    reviewed_at: datetime


@dataclass
class Inspection:
    id: str
    segment_id: str
    inspector_id: str
    upload_id: str
    image_key: str
    image_content_type: str
    status: InspectionStatus
    created_at: datetime
    updated_at: datetime
    notes: str = ""
    inspector_dust_rating: int | None = None
    latitude: float | None = None
    longitude: float | None = None
    attempts: int = 0
    failure_code: str | None = None
    failure_reason: str | None = None
    assessment: AIAssessment | None = None
    review: Review | None = None
    extra: dict = field(default_factory=dict)
