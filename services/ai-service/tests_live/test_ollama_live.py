"""OPTIONAL live test against a running Ollama with the model pulled.

Skipped unless RUN_OLLAMA_LIVE=1. Example (Compose stack running):
    docker compose exec ai-service sh -c "RUN_OLLAMA_LIVE=1 python -m pytest -p no:cacheprovider tests_live -s"
(the runtime image does not contain tests; see docs/LOCAL_SETUP.md for the test-image command)
"""

import io
import os
import time

import pytest

from dusttrack_ai.config import Settings
from dusttrack_ai.ollama import OllamaProvider

pytestmark = pytest.mark.skipif(os.environ.get("RUN_OLLAMA_LIVE") != "1", reason="set RUN_OLLAMA_LIVE=1 to run")


def dusty_road_jpeg() -> bytes:
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (640, 400), (150, 170, 190))  # sky
    draw = ImageDraw.Draw(image)
    draw.polygon([(0, 400), (640, 400), (380, 170), (260, 170)], fill=(85, 85, 90))  # road
    draw.polygon([(0, 400), (150, 400), (290, 185), (262, 176)], fill=(190, 165, 125))  # dusty shoulder
    for x in range(0, 640, 7):
        for y in range(230, 400, 9):
            if (x * y) % 5 < 2:
                draw.ellipse([x, y, x + 3, y + 3], fill=(185, 160, 120))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=88)
    return buffer.getvalue()


def test_live_qwen25vl_assessment():
    settings = Settings()  # OLLAMA_BASE_URL / OLLAMA_MODEL from the environment
    provider = OllamaProvider(settings)
    ready = provider.readiness()
    assert ready["ollama_reachable"] and ready["model_available"], ready
    started = time.monotonic()
    result = provider.assess(dusty_road_jpeg(), "image/jpeg", {"road_category": "ARTERIAL"})
    print(f"\nlive result in {time.monotonic() - started:.1f}s:", result.assessment.model_dump())
    assert result.provider == "ollama" and result.simulated is False and result.model == settings.ollama_model
    assert result.assessment.severity in {"LOW", "MEDIUM", "HIGH"} and result.assessment.explanation
