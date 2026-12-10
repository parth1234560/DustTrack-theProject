"""Image validation that does not trust file names, extensions or headers.

1. The bytes must start with a known signature (magic bytes).
2. The detected type must match the content type declared when the upload
   was requested.
3. Pillow must be able to parse the image, and its decoded format must agree.
4. Dimensions are bounded to reject decompression bombs.
"""

import io

from PIL import Image, UnidentifiedImageError

from ..core.errors import AppError

ALLOWED_CONTENT_TYPES = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
_PIL_FORMATS = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}


def sniff_content_type(data: bytes) -> str | None:
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def validate_image(data: bytes, declared_type: str, max_bytes: int, max_pixels: int) -> str:
    if not data:
        raise AppError(400, "EMPTY_UPLOAD", "Uploaded file is empty")
    if len(data) > max_bytes:
        raise AppError(413, "FILE_TOO_LARGE", f"Image must be at most {max_bytes} bytes")

    detected = sniff_content_type(data)
    if detected is None:
        raise AppError(415, "UNSUPPORTED_IMAGE", "File is not a JPEG, PNG or WebP image")
    if detected != declared_type:
        raise AppError(415, "CONTENT_TYPE_MISMATCH", f"File content is {detected} but {declared_type} was declared")

    try:
        with Image.open(io.BytesIO(data)) as image:
            width, height = image.size
            if width * height > max_pixels:
                raise AppError(413, "IMAGE_TOO_LARGE", "Image dimensions are too large")
            decoded = _PIL_FORMATS.get(image.format or "")
            image.verify()
    except AppError:
        raise
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        raise AppError(415, "CORRUPT_IMAGE", "Image could not be decoded")

    if decoded != detected:
        raise AppError(415, "CONTENT_TYPE_MISMATCH", "Decoded image format does not match its signature")
    return detected
