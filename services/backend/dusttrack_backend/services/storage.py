"""Image storage abstraction.

Keys look like S3 object keys (``inspections/<upload-id>/photo.jpg``) so an
S3 adapter can be dropped in for Phase 2 without changing callers.
"""

import os
import tempfile
from pathlib import Path
from typing import Protocol


class ImageStorage(Protocol):
    def save(self, key: str, data: bytes, content_type: str) -> None: ...
    def read(self, key: str) -> bytes: ...
    def exists(self, key: str) -> bool: ...


class StorageError(Exception):
    pass


class LocalImageStorage:
    """Stores images on a local directory (a Docker volume in Compose)."""

    def __init__(self, base_dir: str):
        self.base = Path(base_dir).resolve()
        self.base.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        path = (self.base / key).resolve()
        if self.base not in path.parents:
            raise StorageError("Invalid storage key")
        return path

    def save(self, key: str, data: bytes, content_type: str) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        # Write atomically so a reader never sees a half-written file.
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".upload-")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
            os.replace(tmp, path)
        except Exception:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise

    def read(self, key: str) -> bytes:
        path = self._path(key)
        if not path.is_file():
            raise StorageError("Image not found")
        return path.read_bytes()

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()
