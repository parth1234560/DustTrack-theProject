"""Inspection workflow orchestration.

Flow: request upload -> PUT image -> submit inspection (PENDING)
      -> background processing (PROCESSING) -> AI service
      -> COMPLETED (assessment stored) or FAILED (record preserved, retryable)
"""

import hashlib
import logging
import uuid
from datetime import datetime, timedelta, timezone

from pydantic import ValidationError

from ..core.config import Settings
from ..core.errors import AppError
from ..models.domain import (
    AIAssessment,
    Inspection,
    InspectionStatus,
    Review,
    Role,
    Severity,
    Upload,
    UploadStatus,
    User,
)
from ..repositories.base import InspectionRepository, SegmentRepository, UploadRepository
from ..schemas.ai import AIAssessmentPayload
from .ai_client import AIClient, AIServiceError
from .image_validation import ALLOWED_CONTENT_TYPES, validate_image
from .storage import ImageStorage, StorageError

logger = logging.getLogger(__name__)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class InspectionService:
    def __init__(self, settings: Settings, segments: SegmentRepository, uploads: UploadRepository,
                 inspections: InspectionRepository, storage: ImageStorage, ai_client: AIClient):
        self.settings = settings
        self.segments = segments
        self.uploads = uploads
        self.inspections = inspections
        self.storage = storage
        self.ai = ai_client

    # ---------- uploads ----------

    def create_upload(self, user: User, content_type: str) -> Upload:
        if content_type not in ALLOWED_CONTENT_TYPES:
            raise AppError(415, "UNSUPPORTED_IMAGE", "content_type must be image/jpeg, image/png or image/webp")
        upload_id = uuid.uuid4().hex
        now = utcnow()
        upload = Upload(
            id=upload_id,
            owner_id=user.id,
            content_type=content_type,
            # The server picks the key; client file names are never used.
            image_key=f"inspections/{upload_id}/photo.{ALLOWED_CONTENT_TYPES[content_type]}",
            status=UploadStatus.AWAITING_UPLOAD,
            created_at=now,
            expires_at=now + timedelta(seconds=self.settings.upload_url_ttl_seconds),
        )
        self.uploads.create(upload)
        return upload

    def receive_upload(self, user: User, upload_id: str, data: bytes, header_content_type: str | None) -> Upload:
        upload = self.uploads.get(upload_id)
        if not upload or upload.owner_id != user.id:
            raise AppError(404, "UPLOAD_NOT_FOUND", "Upload not found")
        if upload.status != UploadStatus.AWAITING_UPLOAD:
            raise AppError(409, "UPLOAD_ALREADY_COMPLETED", "This upload URL has already been used")
        if utcnow() > upload.expires_at:
            raise AppError(410, "UPLOAD_EXPIRED", "Upload URL has expired, request a new one")
        if header_content_type and header_content_type.split(";")[0].strip() != upload.content_type:
            raise AppError(415, "CONTENT_TYPE_MISMATCH", f"Content-Type must be {upload.content_type}")

        validate_image(data, upload.content_type, self.settings.max_upload_bytes, self.settings.max_image_pixels)
        self.storage.save(upload.image_key, data, upload.content_type)
        digest = hashlib.sha256(data).hexdigest()
        self.uploads.mark_uploaded(upload.id, len(data), digest)
        logger.info("Stored upload %s (%d bytes)", upload.id, len(data))
        return self.uploads.get(upload.id)

    # ---------- inspections ----------

    def create_inspection(self, user: User, *, segment_id: str, upload_id: str, notes: str,
                          inspector_dust_rating: int | None, latitude: float | None,
                          longitude: float | None) -> Inspection:
        segment = self.segments.get(segment_id)
        if not segment:
            raise AppError(404, "SEGMENT_NOT_FOUND", "Road segment not found")
        upload = self.uploads.get(upload_id)
        if not upload or upload.owner_id != user.id:
            raise AppError(404, "UPLOAD_NOT_FOUND", "Upload not found")
        if upload.status == UploadStatus.AWAITING_UPLOAD:
            raise AppError(409, "UPLOAD_INCOMPLETE", "Image has not been uploaded yet")
        if not self.uploads.consume(upload_id):
            raise AppError(409, "UPLOAD_ALREADY_USED", "This image has already been submitted")

        now = utcnow()
        inspection = Inspection(
            id=f"INS-{uuid.uuid4().hex[:10].upper()}",
            segment_id=segment.id,
            inspector_id=user.id,
            upload_id=upload.id,
            image_key=upload.image_key,
            image_content_type=upload.content_type,
            status=InspectionStatus.PENDING,
            created_at=now,
            updated_at=now,
            notes=notes,
            inspector_dust_rating=inspector_dust_rating,
            latitude=latitude,
            longitude=longitude,
        )
        self.inspections.create(inspection)
        logger.info("Inspection created", extra={"inspection_id": inspection.id})
        return inspection

    def get_for_user(self, user: User, inspection_id: str) -> Inspection:
        inspection = self.inspections.get(inspection_id)
        # Inspectors may only see their own; 404 rather than 403 avoids leaking IDs.
        if not inspection or (user.role == Role.INSPECTOR and inspection.inspector_id != user.id):
            raise AppError(404, "INSPECTION_NOT_FOUND", "Inspection not found")
        return inspection

    def list_for_user(self, user: User, *, segment_id=None, status=None, severity=None) -> list[Inspection]:
        inspector_id = user.id if user.role == Role.INSPECTOR else None
        return self.inspections.list(inspector_id=inspector_id, segment_id=segment_id, status=status,
                                     severity=severity)

    def read_image(self, user: User, inspection_id: str) -> tuple[bytes, str]:
        inspection = self.get_for_user(user, inspection_id)
        try:
            return self.storage.read(inspection.image_key), inspection.image_content_type
        except StorageError:
            raise AppError(404, "IMAGE_NOT_FOUND", "Inspection image not found")

    def retry(self, user: User, inspection_id: str) -> Inspection:
        inspection = self.get_for_user(user, inspection_id)
        if inspection.status != InspectionStatus.FAILED:
            raise AppError(409, "NOT_RETRYABLE", "Only FAILED inspections can be retried")
        if not self.inspections.transition(inspection_id, {InspectionStatus.FAILED}, InspectionStatus.PENDING):
            raise AppError(409, "NOT_RETRYABLE", "Inspection status changed, refresh and try again")
        logger.info("Inspection retry requested", extra={"inspection_id": inspection_id})
        return self.inspections.get(inspection_id)

    def review(self, user: User, inspection_id: str, severity: Severity, notes: str) -> Inspection:
        inspection = self.get_for_user(user, inspection_id)
        if inspection.status != InspectionStatus.COMPLETED:
            raise AppError(409, "NOT_REVIEWABLE", "Only COMPLETED inspections can be reviewed")
        inspection.review = Review(severity=severity, notes=notes, reviewer_id=user.id, reviewed_at=utcnow())
        inspection.updated_at = utcnow()
        self.inspections.save(inspection)
        logger.info("Inspection reviewed", extra={"inspection_id": inspection_id})
        return inspection

    # ---------- background processing ----------

    def process(self, inspection_id: str) -> None:
        """Runs the AI assessment. Never raises: every outcome is persisted."""
        if not self.inspections.transition(inspection_id, {InspectionStatus.PENDING}, InspectionStatus.PROCESSING):
            logger.warning("Skipping processing: inspection not PENDING", extra={"inspection_id": inspection_id})
            return
        inspection = self.inspections.get(inspection_id)
        inspection.attempts += 1
        inspection.failure_code = None
        inspection.failure_reason = None
        self.inspections.save(inspection)

        try:
            segment = self.segments.get(inspection.segment_id)
            result = self.ai.assess(
                inspection.id,
                inspection.image_key,
                inspection.image_content_type,
                {"road_name": segment.name if segment else None,
                 "road_category": segment.road_category.value if segment else None},
            )
            try:
                payload = AIAssessmentPayload.model_validate(result)
            except ValidationError:
                raise AIServiceError("AI_INVALID_RESPONSE", "AI service response failed schema validation")
            if payload.inspection_id != inspection.id:
                raise AIServiceError("AI_INVALID_RESPONSE", "AI service returned an assessment for another inspection")

            inspection.assessment = AIAssessment(
                severity=payload.severity,
                observations=payload.observations,
                recommended_action=payload.recommended_action,
                assessment_confidence=payload.assessment_confidence,
                requires_human_review=payload.requires_human_review,
                model=payload.model,
                provider=payload.provider,
                simulated=payload.simulated,
                assessed_at=utcnow(),
                explanation=payload.explanation,
            )
            inspection.status = InspectionStatus.COMPLETED
            logger.info("Inspection completed (severity=%s, provider=%s)", payload.severity.value, payload.provider,
                        extra={"inspection_id": inspection.id})
        except AIServiceError as exc:
            inspection.status = InspectionStatus.FAILED
            inspection.failure_code = exc.code
            inspection.failure_reason = exc.message
            logger.warning("AI assessment failed: %s", exc.code, extra={"inspection_id": inspection.id})
        except Exception:
            inspection.status = InspectionStatus.FAILED
            inspection.failure_code = "INTERNAL_ERROR"
            inspection.failure_reason = "Unexpected error while processing the inspection"
            logger.exception("Unexpected processing error", extra={"inspection_id": inspection.id})

        inspection.updated_at = utcnow()
        self.inspections.save(inspection)

    def recover_stale(self) -> int:
        """Marks inspections orphaned by a restart as FAILED so they can be retried."""
        cutoff = utcnow() - timedelta(minutes=self.settings.stale_processing_minutes)
        stale = self.inspections.list_stale({InspectionStatus.PENDING, InspectionStatus.PROCESSING}, cutoff)
        for inspection in stale:
            inspection.status = InspectionStatus.FAILED
            inspection.failure_code = "PROCESSING_INTERRUPTED"
            inspection.failure_reason = "Processing was interrupted (service restart). Use retry to reprocess."
            inspection.updated_at = utcnow()
            self.inspections.save(inspection)
        if stale:
            logger.warning("Marked %d interrupted inspections as FAILED", len(stale))
        return len(stale)
