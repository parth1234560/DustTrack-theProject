"""Resolves image references to bytes (read-only volume: Docker volume locally, EFS on EKS)."""

import base64
import re
from pathlib import Path

from .providers import ProviderError

_REFERENCE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9/_.-]{0,255}$")
_SIGNATURES = {
    "image/jpeg": lambda b: b.startswith(b"\xff\xd8\xff"),
    "image/png": lambda b: b.startswith(b"\x89PNG\r\n\x1a\n"),
    "image/webp": lambda b: len(b) >= 12 and b[:4] == b"RIFF" and b[8:12] == b"WEBP",
}


class LocalImageSource:
    def __init__(self, root: str):
        self.root = Path(root).resolve()

    def read(self, reference: str) -> bytes:
        if not _REFERENCE.match(reference) or ".." in reference.split("/"):
            raise ProviderError(400, "INVALID_IMAGE_REFERENCE", "Image reference is not a valid storage key")
        path = (self.root / reference).resolve()
        if self.root not in path.parents:
            raise ProviderError(400, "INVALID_IMAGE_REFERENCE", "Image reference is outside the image store")
        if not path.is_file():
            raise ProviderError(404, "IMAGE_NOT_FOUND", "Referenced image does not exist")
        return path.read_bytes()


def load_image(source: LocalImageSource, reference: str | None, image_base64: str | None, media_type: str,
               max_bytes: int) -> bytes:
    data = source.read(reference) if reference else base64.b64decode(image_base64)
    if not data:
        raise ProviderError(400, "EMPTY_IMAGE", "Image is empty")
    if len(data) > max_bytes:
        raise ProviderError(413, "IMAGE_TOO_LARGE", f"Image exceeds {max_bytes} bytes")
    if not _SIGNATURES[media_type](data):
        raise ProviderError(415, "MEDIA_TYPE_MISMATCH", f"Image bytes are not {media_type}")
    return data
