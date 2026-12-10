"""AI provider abstraction and model-agnostic output handling.

The only inference provider is Ollama (dusttrack_ai/ollama.py). This module keeps
the provider interface, strict output parsing and the measurement-claim filter.
"""

import json
import logging
import re
from typing import Protocol

from pydantic import ValidationError

from .config import Settings
from .schemas import ModelAssessment

logger = logging.getLogger(__name__)

_MEASUREMENT_CLAIM = re.compile(
    r"\bPM\s*[-_]?\s*(2[.,]?5|10)\b|µg|ug/m|micrograms?|\bAQI\b|air[- ]quality index|particulate (count|concentration)",
    re.IGNORECASE,
)


class ProviderError(Exception):
    def __init__(self, status_code: int, code: str, message: str, retry_after: int | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.retry_after = retry_after  # seconds; sent as a Retry-After header


class ProviderResult:
    def __init__(self, assessment: ModelAssessment, model: str, provider: str, simulated: bool):
        self.assessment = assessment
        self.model = model
        self.provider = provider
        self.simulated = simulated


class AIProvider(Protocol):
    name: str

    def assess(self, image: bytes, media_type: str, context: dict) -> ProviderResult: ...


# ---------------------------------------------------------------- parsing


def parse_model_output(text: str) -> ModelAssessment:
    """Extracts and strictly validates the JSON object produced by the model."""
    cleaned = text.strip()
    fenced = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, re.DOTALL | re.IGNORECASE)
    if fenced:
        cleaned = fenced.group(1)
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end <= start:
        raise ProviderError(502, "INVALID_MODEL_RESPONSE", "Model did not return a JSON object")
    try:
        data = json.loads(cleaned[start:end + 1])
    except json.JSONDecodeError:
        raise ProviderError(502, "INVALID_MODEL_RESPONSE", "Model returned malformed JSON")
    try:
        assessment = ModelAssessment.model_validate(data)
    except ValidationError as exc:
        fields = ", ".join(sorted({".".join(map(str, e["loc"])) for e in exc.errors()}))
        raise ProviderError(502, "INVALID_MODEL_RESPONSE", f"Model JSON failed validation ({fields})")
    return remove_measurement_claims(assessment)


def remove_measurement_claims(assessment: ModelAssessment) -> ModelAssessment:
    """A photo cannot measure PM2.5/PM10; drop any sentence claiming otherwise."""
    if _MEASUREMENT_CLAIM.search(assessment.recommended_action):
        raise ProviderError(502, "INVALID_MODEL_RESPONSE", "Model output claimed a pollution measurement")
    kept = [obs for obs in assessment.observations if not _MEASUREMENT_CLAIM.search(obs)]
    if not kept:
        raise ProviderError(502, "INVALID_MODEL_RESPONSE", "Model output contained only measurement claims")
    if len(kept) != len(assessment.observations):
        logger.warning("Removed %d observation(s) with measurement claims", len(assessment.observations) - len(kept))
    explanation = assessment.explanation
    if _MEASUREMENT_CLAIM.search(explanation):
        sentences = [s for s in re.split(r"(?<=[.!?])\s+", explanation) if s and not _MEASUREMENT_CLAIM.search(s)]
        explanation = " ".join(sentences) or "Severity based on the visible dust and debris listed in the observations."
        logger.warning("Removed measurement claims from the explanation")
    return assessment.model_copy(update={"observations": kept, "explanation": explanation})


def requires_human_review(assessment: ModelAssessment) -> bool:
    return (not assessment.road_visible) or assessment.assessment_confidence != "HIGH" or assessment.severity == "HIGH"


def build_provider(settings: Settings) -> AIProvider:
    """Ollama is the only provider. There is no fallback to any other provider or to fake output."""
    from .ollama import OllamaProvider

    return OllamaProvider(settings)
