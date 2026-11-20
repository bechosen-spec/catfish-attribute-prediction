"""Tests for presentation-only upload preview decoding."""

from io import BytesIO

import pytest
from PIL import Image

from src.preview import PreviewError, prepare_preview
from src.preprocessing import load_image, prepare_prediction_input


def _encoded(image: Image.Image, image_format: str, **save_options: object) -> bytes:
    output = BytesIO()
    image.save(output, format=image_format, **save_options)
    return output.getvalue()


def test_prepare_preview_decodes_rgb_jpeg() -> None:
    data = _encoded(Image.new("RGB", (18, 12), (12, 34, 56)), "JPEG")

    preview = prepare_preview(data)

    assert preview.image_format == "JPEG"
    assert preview.image.mode == "RGB"
    assert preview.image.size == (18, 12)
    assert preview.image.getpixel((0, 0))[0] == pytest.approx(12, abs=2)


def test_prepare_preview_flattens_rgba_png_onto_white() -> None:
    image = Image.new("RGBA", (2, 1), (10, 20, 30, 255))
    image.putpixel((1, 0), (200, 10, 20, 0))

    preview = prepare_preview(_encoded(image, "PNG"))

    assert preview.image_format == "PNG"
    assert preview.image.mode == "RGB"
    assert preview.image.getpixel((0, 0)) == (10, 20, 30)
    assert preview.image.getpixel((1, 0)) == (255, 255, 255)


def test_prepare_preview_flattens_transparent_palette_png() -> None:
    image = Image.new("P", (2, 1))
    image.putpalette([255, 0, 0, 0, 0, 255] + [0, 0, 0] * 254)
    image.putdata([0, 1])
    image.info["transparency"] = 1

    preview = prepare_preview(_encoded(image, "PNG", transparency=1))

    assert preview.image.getpixel((0, 0)) == (255, 0, 0)
    assert preview.image.getpixel((1, 0)) == (255, 255, 255)


def test_prepare_preview_applies_exif_orientation() -> None:
    image = Image.new("RGB", (6, 4), (80, 120, 160))
    exif = image.getexif()
    exif[274] = 6

    preview = prepare_preview(_encoded(image, "JPEG", exif=exif))

    assert preview.image.size == (4, 6)


def test_prepare_preview_returns_image_detached_from_upload_buffer() -> None:
    preview = prepare_preview(_encoded(Image.new("RGB", (3, 2), "green"), "PNG"))

    preview.image.load()
    assert preview.image.getpixel((1, 1)) == (0, 128, 0)


def test_prepare_preview_rejects_invalid_bytes() -> None:
    with pytest.raises(PreviewError, match="could not be decoded"):
        prepare_preview(b"not an image")


def test_prepare_preview_rejects_unsupported_decodable_format() -> None:
    data = _encoded(Image.new("RGB", (10, 10), "blue"), "GIF")

    with pytest.raises(PreviewError, match="Only JPEG and PNG"):
        prepare_preview(data)


def test_preview_does_not_exhaust_bytes_needed_by_prediction() -> None:
    data = _encoded(Image.new("RGB", (240, 200), (30, 120, 180)), "JPEG")

    preview = prepare_preview(data)
    batch = prepare_prediction_input(load_image(data))

    assert preview.image.size == (240, 200)
    assert batch.shape == (1, 224, 224, 3)
