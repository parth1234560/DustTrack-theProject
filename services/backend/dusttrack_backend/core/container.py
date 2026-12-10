"""Builds the object graph from settings. Adapters are chosen here only."""

from dataclasses import dataclass

from ..repositories.sqlite import (
    Database,
    SqliteInspectionRepository,
    SqliteSegmentRepository,
    SqliteUploadRepository,
    SqliteUserRepository,
)
from ..services.ai_client import AIClient
from ..services.auth_service import LocalAuthService
from ..services.inspection_service import InspectionService
from ..services.storage import ImageStorage, LocalImageStorage
from .config import Settings


@dataclass
class Container:
    settings: Settings
    db: Database
    users: SqliteUserRepository
    segments: SqliteSegmentRepository
    uploads: SqliteUploadRepository
    inspections: SqliteInspectionRepository
    storage: ImageStorage
    ai_client: AIClient
    auth: LocalAuthService
    inspection_service: InspectionService


def build_container(settings: Settings, *, ai_client: AIClient | None = None,
                    storage: ImageStorage | None = None) -> Container:
    db = Database(settings.database_path)
    users = SqliteUserRepository(db)
    segments = SqliteSegmentRepository(db)
    uploads = SqliteUploadRepository(db)
    inspections = SqliteInspectionRepository(db)
    storage = storage or LocalImageStorage(settings.upload_dir)
    ai_client = ai_client or AIClient(settings.ai_service_url, settings.ai_service_timeout_seconds,
                                      settings.internal_api_token)
    auth = LocalAuthService(settings, users)
    service = InspectionService(settings, segments, uploads, inspections, storage, ai_client)
    return Container(settings, db, users, segments, uploads, inspections, storage, ai_client, auth, service)
