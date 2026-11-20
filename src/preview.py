"""Safe, presentation-only decoding for uploaded image previews.

This module deliberately does not participate in validation or prediction.
Those paths keep using their existing image loading and preprocessing code.
"""

from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO

from PIL import Image, ImageOps, UnidentifiedImageError

from src.config import MAX_FILE_BYTES, SUPPORTED_FORMATS


class PreviewError(ValueError):
    """Raised when an upload cannot be decoded for display."""


@dataclass(frozen=True)
class PreparedPreview:
    """A detached RGB preview plus display metadata."""

    image: Image.Image
    image_format: str


def prepare_preview(data: bytes) -> PreparedPreview:
    """Decode an upload into a browser-friendly, detached RGB image.

    EXIF orientation is applied before dimensions are reported. Transparent
    pixels are composited onto white so RGBA and palette PNGs render
    consistently in Streamlit and browsers.
    """
    if not data:
        raise PreviewError("The selected file is empty.")
    if len(data) > MAX_FILE_BYTES:
        raise PreviewError("The selected image is larger than the 10 MB limit.")
    try:
        with Image.open(BytesIO(data)) as source:
            image_format = source.format or "Image"
            if image_format not in SUPPORTED_FORMATS:
                raise PreviewError("Only JPEG and PNG images are supported.")
            source.load()
            oriented = ImageOps.exif_transpose(source)

            if "A" in oriented.getbands() or "transparency" in oriented.info:
                rgba = oriented.convert("RGBA")
                background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
                background.alpha_composite(rgba)
                rendered = background.convert("RGB")
            else:
                rendered = oriented.convert("RGB")

            rendered.load()
            return PreparedPreview(image=rendered.copy(), image_format=image_format)
    except PreviewError:
        raise
    except (OSError, SyntaxError, UnidentifiedImageError, ValueError) as exc:
        raise PreviewError("The selected file could not be decoded for preview.") from exc
