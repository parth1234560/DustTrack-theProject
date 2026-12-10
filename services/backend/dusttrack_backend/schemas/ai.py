"""Contract of the AI service response, validated again on the backend side."""

from typing import Literal

from pydantic import BaseModel, Field

from ..models.domain import Severity


class AIAssessmentPayload(BaseModel):
    inspection_id: str
    severity: Severity
    observations: list[str] = Field(min_length=1, max_length=8)
    recommended_action: str = Field(min_length=1, max_length=400)
    explanation: str = Field(default="", max_length=800)
    assessment_confidence: Literal["LOW", "MEDIUM", "HIGH"]
    requires_human_review: bool
    model: str
    provider: Literal["ollama"]
    simulated: bool
