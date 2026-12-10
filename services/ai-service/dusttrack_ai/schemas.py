"""Request/response contracts for the AI service and the model's own output."""

import base64
import binascii
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

SeverityLevel = Literal["LOW", "MEDIUM", "HIGH"]
ConfidenceLevel = Literal["LOW", "MEDIUM", "HIGH"]
MediaType = Literal["image/jpeg", "image/png", "image/webp"]


class AssessRequest(BaseModel):
    inspection_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    image_reference: str | None = Field(default=None, max_length=256,
                                        description="Storage key resolved by the AI service's image source")
    image_base64: str | None = Field(default=None, description="Alternative: inline base64 image bytes")
    media_type: MediaType = "image/jpeg"
    context: dict[str, str | None] = Field(default_factory=dict,
                                           description="Optional non-sensitive hints, e.g. road_category")

    @model_validator(mode="after")
    def _exactly_one_image(self):
        if bool(self.image_reference) == bool(self.image_base64):
            raise ValueError("Provide exactly one of image_reference or image_base64")
        return self

    @field_validator("image_base64")
    @classmethod
    def _valid_base64(cls, value):
        if value is not None:
            try:
                base64.b64decode(value, validate=True)
            except (binascii.Error, ValueError):
                raise ValueError("image_base64 is not valid base64")
        return value


class ModelAssessment(BaseModel):
    """The JSON object the vision model must return (validated strictly)."""

    road_visible: bool
    severity: SeverityLevel
    observations: list[str] = Field(min_length=1, max_length=6)
    recommended_action: str = Field(min_length=3, max_length=300)
    explanation: str = Field(min_length=3, max_length=600,
                             description="Why this severity was chosen, based on what is visible")
    assessment_confidence: ConfidenceLevel

    @field_validator("severity", "assessment_confidence", mode="before")
    @classmethod
    def _upper(cls, value):
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("observations")
    @classmethod
    def _clean_observations(cls, value: list[str]) -> list[str]:
        cleaned = [" ".join(item.split())[:200] for item in value if isinstance(item, str) and item.strip()]
        if not cleaned:
            raise ValueError("observations must contain at least one non-empty string")
        return cleaned


class AssessResponse(BaseModel):
    inspection_id: str
    severity: SeverityLevel
    observations: list[str]
    recommended_action: str
    explanation: str
    assessment_confidence: ConfidenceLevel
    requires_human_review: bool
    model: str
    provider: Literal["ollama"]
    simulated: bool
    disclaimer: str = ("Visual assessment of visible dust/debris only; not a PM2.5/PM10 or air-quality "
                       "measurement. Supervisor review required.")


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorDetail
