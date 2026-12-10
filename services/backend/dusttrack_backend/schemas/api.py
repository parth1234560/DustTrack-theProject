"""Public API request/response schemas (rendered in OpenAPI / Swagger)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from ..models.domain import InspectionStatus, RoadCategory, Role, Severity

# ---------- common ----------


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorDetail


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    service: str
    version: str
    checks: dict[str, str]


# ---------- auth ----------


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class UserOut(BaseModel):
    id: str
    username: str
    display_name: str
    role: Role


class LoginResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_at: datetime
    user: UserOut
    auth_mode: str


# ---------- segments ----------


class LatestInspectionSummary(BaseModel):
    inspection_id: str
    status: InspectionStatus
    severity: Severity | None
    priority_score: int | None
    priority_category: str | None
    created_at: datetime


class SegmentOut(BaseModel):
    id: str
    name: str
    ward: str
    road_category: RoadCategory
    length_km: float
    latitude: float
    longitude: float
    coordinates: list[list[float]] = Field(description="GeoJSON LineString coordinates, [longitude, latitude]")
    description: str
    inspection_count: int = 0
    latest_inspection: LatestInspectionSummary | None = None


class SegmentListResponse(BaseModel):
    items: list[SegmentOut]
    total: int


# ---------- uploads ----------


class UploadUrlRequest(BaseModel):
    content_type: Literal["image/jpeg", "image/png", "image/webp"]


class UploadUrlResponse(BaseModel):
    upload_id: str
    upload_url: str = Field(description="Relative URLs are relative to the API base URL; absolute URLs (S3) are used as-is")
    method: Literal["PUT"] = "PUT"
    content_type: str
    max_bytes: int
    expires_at: datetime
    storage: str


class UploadCompleteResponse(BaseModel):
    upload_id: str
    status: str
    size_bytes: int


# ---------- inspections ----------


class InspectionCreate(BaseModel):
    segment_id: str = Field(min_length=1, max_length=40)
    upload_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    notes: str = Field(default="", max_length=1000)
    inspector_dust_rating: int | None = Field(default=None, ge=0, le=3,
                                              description="Optional inspector estimate: 0 clean .. 3 heavy")
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)

    @field_validator("notes")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()


class AssessmentOut(BaseModel):
    severity: Severity
    observations: list[str]
    recommended_action: str
    explanation: str
    assessment_confidence: str
    requires_human_review: bool
    model: str
    provider: str
    simulated: bool
    assessed_at: datetime
    disclaimer: str


class ReviewOut(BaseModel):
    severity: Severity
    notes: str
    reviewer_id: str
    reviewed_at: datetime


class PriorityFactorOut(BaseModel):
    name: str
    value: str
    points: float
    explanation: str


class PriorityOut(BaseModel):
    score: int = Field(ge=0, le=100)
    category: Literal["LOW", "MEDIUM", "HIGH"]
    basis: str
    factors: list[PriorityFactorOut]
    note: str = "Calculated by a documented business rule, not by AI."


class InspectionOut(BaseModel):
    id: str
    segment_id: str
    segment_name: str | None
    inspector_id: str
    status: InspectionStatus
    notes: str
    inspector_dust_rating: int | None
    latitude: float | None
    longitude: float | None
    attempts: int
    failure_code: str | None
    failure_reason: str | None
    image_url: str
    effective_severity: Severity | None
    assessment: AssessmentOut | None
    review: ReviewOut | None
    priority: PriorityOut | None
    created_at: datetime
    updated_at: datetime


class InspectionListResponse(BaseModel):
    items: list[InspectionOut]
    total: int
    limit: int
    offset: int


class ReviewRequest(BaseModel):
    severity: Severity
    notes: str = Field(default="", max_length=1000)


# ---------- dashboard ----------


class DashboardStats(BaseModel):
    total_inspections: int
    by_status: dict[str, int]
    by_severity: dict[str, int]
    by_priority: dict[str, int]
    awaiting_review: int
    average_priority_score: float | None
    segments_total: int
    segments_inspected: int
    top_priority_segments: list[dict]
    ai_provider_counts: dict[str, int]
