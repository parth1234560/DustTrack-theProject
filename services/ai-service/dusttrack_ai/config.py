from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore")

    service_name: str = "dusttrack-ai"
    log_level: str = "INFO"

    # Ollama is the only inference provider. No fallback to another provider or to fake output.
    ai_provider: Literal["ollama"] = "ollama"

    # ---- Ollama (separate container / Kubernetes Deployment) ----
    # Required, environment-specific: no default is baked into the code.
    #   Docker Compose: http://ollama:11434
    #   AWS EKS:        http://ollama-inference:11434
    ollama_base_url: str
    # Verified Ollama library tag for Qwen2.5-VL-3B-Instruct, Q4_K_M: qwen2.5vl:3b-q4_K_M
    ollama_model: str = Field(min_length=1)
    # CPU inference of a 3.8B vision model takes tens of seconds; keep the backend's
    # AI_SERVICE_TIMEOUT_SECONDS above OLLAMA_TOTAL_DEADLINE_SECONDS.
    ollama_timeout_seconds: float = Field(default=240.0, gt=0, le=1800)
    ollama_connect_timeout_seconds: float = Field(default=5.0, gt=0, le=60)
    ollama_total_deadline_seconds: float = Field(default=280.0, gt=0, le=3600)
    ollama_connect_retries: int = Field(default=1, ge=0, le=3)
    ollama_num_predict: int = Field(default=600, ge=100, le=4000)
    # Image tokens for Qwen2.5-VL grow with resolution (~1 token per 28x28 px patch); 8192 covers
    # typical phone photos. KV cache cost is small for a 3B model (~36 KB per token).
    ollama_num_ctx: int = Field(default=8192, ge=1024, le=32768)
    ollama_keep_alive: str = "30m"
    # Longest side (px) the photo is shrunk to before it is sent; 0 = send as uploaded.
    # Keeps the request small (a 5 MB phone photo becomes ~60 KB). It does NOT speed up
    # inference: Ollama rescales every image to a fixed token budget (measured: ~1,070
    # image tokens at 448, 512 and 640 px). See DEVELOPMENT_DECISIONS D20.
    ollama_image_max_side: int = Field(default=640, ge=0, le=4096)
    # CPU threads for inference; None = Ollama's default (physical cores only).
    ollama_num_thread: int | None = Field(default=None, ge=1, le=64)
    ollama_parse_attempts: int = Field(default=2, ge=1, le=3)
    # Send a JSON schema as Ollama's "format" (structured outputs); false = plain "json" mode.
    ollama_structured_output: bool = True

    @field_validator("ollama_base_url")
    @classmethod
    def _http_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if not value.startswith(("http://", "https://")):
            raise ValueError("OLLAMA_BASE_URL must be an http(s) URL, e.g. http://ollama:11434")
        return value

    # Where image references are resolved (shared read-only volume: Docker named
    # volume locally, ReadWriteMany PVC on EKS).
    image_source: Literal["local"] = "local"
    image_root: str = "/data/uploads"
    max_image_bytes: int = Field(default=3_750_000, gt=0)

    # If set, callers must send X-Internal-Token with this value.
    internal_api_token: str | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
