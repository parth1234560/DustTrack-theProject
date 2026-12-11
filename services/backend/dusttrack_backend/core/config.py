"""Environment-driven configuration for the backend service.

Every setting can be overridden with an environment variable of the same name
(case-insensitive). Nothing here should ever contain a real secret.
"""

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore")

    service_name: str = "dusttrack-backend"
    app_env: str = "local"
    log_level: str = "INFO"

    # Persistence adapters. Only the local adapters exist in Phase 1;
    # Phase 2 adds "dynamodb" and "s3".
    repository_backend: Literal["sqlite"] = "sqlite"
    storage_backend: Literal["local"] = "local"
    database_path: str = "/data/db/dusttrack.db"
    upload_dir: str = "/data/uploads"
    seed_demo_data: bool = True

    # Upload rules. 3.75 MB matches the Bedrock Converse per-image limit.
    max_upload_bytes: int = Field(default=3_750_000, gt=0)
    upload_url_ttl_seconds: int = Field(default=900, gt=0)
    max_image_pixels: int = Field(default=40_000_000, gt=0)

    # AI service (internal, never exposed to the browser).
    ai_service_url: str = "http://ai-service:8001"
    ai_service_timeout_seconds: float = Field(default=60.0, gt=0)
    internal_api_token: str | None = None

    # Inspections stuck in PENDING/PROCESSING longer than this at startup are
    # marked FAILED (retryable) so they are never silently lost.
    stale_processing_minutes: int = Field(default=5, gt=0)

    # Authentication. "local" is a development adapter, NOT production-secure
    # (Docker Compose). "cognito" uses an Amazon Cognito user pool (EKS).
    auth_mode: Literal["local", "cognito"] = "local"
    auth_secret: str | None = None
    token_ttl_minutes: int = Field(default=480, gt=0)
    demo_inspector_password: str | None = None
    demo_supervisor_password: str | None = None
    # AUTH_MODE=cognito only. Region defaults to the prefix of the pool id.
    cognito_user_pool_id: str | None = None
    cognito_client_id: str | None = None
    cognito_region: str | None = None

    # Comma-separated list. Empty means no cross-origin access (same-origin via Nginx).
    cors_origins: str = ""

    @field_validator("ai_service_url")
    @classmethod
    def _strip_slash(cls, value: str) -> str:
        return value.rstrip("/")

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
