"""Create leakage-safe RGB inputs for the experimental three-class validator.

The supplied catfish set is dominated by transparent cut-outs.  Training on
those files directly would make alpha/background style a near-perfect class
shortcut.  This script composites both fish classes onto backgrounds drawn
only from the same split.  It preserves every source group assignment from the
audited manifest and leaves the one genuine catfish scene intact.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import random
from pathlib import Path
from typing import Iterable, Sequence

import numpy as np
from PIL import Image, ImageOps


IMAGE_SIZE = 224
SEED = 20261018


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--train-fish-variants", type=int, default=2)
    return parser.parse_args()


def read_manifest(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def write_manifest(path: Path, rows: Sequence[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "path",
        "class_name",
        "class_index",
        "split",
        "group_id",
        "source_path",
        "background_path",
        "variant",
    ]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def _open_rgb(path: Path, rotation: str = "0") -> Image.Image:
    with Image.open(path) as source:
        image = ImageOps.exif_transpose(source).convert("RGB")
    degrees = float(rotation or 0)
    if degrees:
        image = image.rotate(-degrees, expand=True, resample=Image.Resampling.BICUBIC)
    return image


def _white_background_alpha(image: Image.Image) -> Image.Image:
    """Estimate a soft foreground alpha for the owner-supplied white cut-outs."""
    pixels = np.asarray(image.convert("RGB"), dtype=np.int16)
    distance_from_white = np.max(255 - pixels, axis=2)
    alpha = np.clip((distance_from_white - 7) * 7, 0, 255).astype(np.uint8)
    return Image.fromarray(alpha)


def _foreground(root: Path, row: dict) -> Image.Image | None:
    source_path = root / row["path"]
    if row["class_name"] == "other_fish":
        image = _open_rgb(source_path)
        with Image.open(root / row["mask_path"]) as mask_source:
            mask = mask_source.convert("L").resize(image.size, Image.Resampling.NEAREST)
        foreground = image.convert("RGBA")
        foreground.putalpha(mask)
        return foreground

    with Image.open(source_path) as source:
        source = ImageOps.exif_transpose(source)
        if "A" in source.getbands():
            return source.convert("RGBA")
        image = source.convert("RGB")

    pixels = np.asarray(image)
    white_fraction = float(np.mean(np.all(pixels > 235, axis=2)))
    if white_fraction < 0.5:
        return None
    foreground = image.convert("RGBA")
    foreground.putalpha(_white_background_alpha(image))
    return foreground


def _crop_to_alpha(foreground: Image.Image) -> Image.Image:
    alpha = foreground.getchannel("A")
    bbox = alpha.point(lambda value: 255 if value > 10 else 0).getbbox()
    if bbox is None:
        raise ValueError("Foreground mask is empty")
    return foreground.crop(bbox)


def _composite(foreground: Image.Image, background: Image.Image, rng: random.Random) -> Image.Image:
    canvas = ImageOps.fit(background, (IMAGE_SIZE, IMAGE_SIZE), method=Image.Resampling.LANCZOS)
    fish = _crop_to_alpha(foreground)
    fish = fish.transpose(Image.Transpose.FLIP_LEFT_RIGHT) if rng.random() < 0.5 else fish
    fish = fish.rotate(rng.uniform(-10, 10), expand=True, resample=Image.Resampling.BICUBIC)
    maximum_width = int(IMAGE_SIZE * rng.uniform(0.58, 0.84))
    maximum_height = int(IMAGE_SIZE * rng.uniform(0.42, 0.72))
    scale = min(maximum_width / fish.width, maximum_height / fish.height)
    size = (max(1, round(fish.width * scale)), max(1, round(fish.height * scale)))
    fish = fish.resize(size, Image.Resampling.LANCZOS)
    x = rng.randint(0, IMAGE_SIZE - fish.width)
    y = rng.randint(0, IMAGE_SIZE - fish.height)
    canvas.paste(fish, (x, y), fish)
    return canvas


def _safe_name(row: dict, variant: int) -> str:
    identity = f'{row["path"]}:{variant}'.encode("utf-8")
    return hashlib.sha256(identity).hexdigest()[:20] + ".jpg"


def materialize(root: Path, rows: Iterable[dict], seed: int, train_variants: int) -> list[dict]:
    rows = list(rows)
    foreground_cache: dict[str, Image.Image | None] = {}
    backgrounds = {
        split: [row for row in rows if row["split"] == split and row["class_name"] == "non_fish"]
        for split in ("train", "validation", "test")
    }
    output_rows = []
    for row in rows:
        variants = train_variants if row["split"] == "train" and row["class_name"] != "non_fish" else 1
        for variant in range(variants):
            rng = random.Random(f'{seed}:{row["path"]}:{variant}')
            background_path = ""
            relative = (
                Path("data/training/materialized/v1")
                / row["split"]
                / row["class_name"]
                / _safe_name(row, variant)
            )
            target = root / relative
            if row["class_name"] != "non_fish":
                if row["path"] not in foreground_cache:
                    foreground_cache[row["path"]] = _foreground(root, row)
                foreground = foreground_cache[row["path"]]
                if foreground is not None:
                    background_path = rng.choice(backgrounds[row["split"]])["path"]
            if target.exists() and target.stat().st_size:
                output_rows.append(
                    {
                        "path": str(relative),
                        "class_name": row["class_name"],
                        "class_index": row["class_index"],
                        "split": row["split"],
                        "group_id": row["group_id"],
                        "source_path": row["path"],
                        "background_path": background_path,
                        "variant": variant,
                    }
                )
                continue
            if row["class_name"] == "non_fish":
                result = ImageOps.fit(
                    _open_rgb(root / row["path"], row.get("rotation", "0")),
                    (IMAGE_SIZE, IMAGE_SIZE),
                    method=Image.Resampling.LANCZOS,
                )
            else:
                if foreground is None:
                    result = ImageOps.fit(
                        _open_rgb(root / row["path"]),
                        (IMAGE_SIZE, IMAGE_SIZE),
                        method=Image.Resampling.LANCZOS,
                    )
                else:
                    background_row = next(
                        candidate
                        for candidate in backgrounds[row["split"]]
                        if candidate["path"] == background_path
                    )
                    background = _open_rgb(
                        root / background_path, background_row.get("rotation", "0")
                    )
                    result = _composite(foreground, background, rng)

            target.parent.mkdir(parents=True, exist_ok=True)
            result.save(target, "JPEG", quality=92, optimize=True)
            output_rows.append(
                {
                    "path": str(relative),
                    "class_name": row["class_name"],
                    "class_index": row["class_index"],
                    "split": row["split"],
                    "group_id": row["group_id"],
                    "source_path": row["path"],
                    "background_path": background_path,
                    "variant": variant,
                }
            )
    return output_rows


def main() -> None:
    args = parse_args()
    root = args.root.resolve()
    source = read_manifest(root / "data/training/validator/manifest.csv")
    rows = materialize(root, source, args.seed, args.train_fish_variants)
    write_manifest(root / "data/training/validator/materialized_manifest.csv", rows)
    counts = {}
    for split in ("train", "validation", "test"):
        counts[split] = {
            class_name: sum(
                row["split"] == split and row["class_name"] == class_name for row in rows
            )
            for class_name in ("catfish", "other_fish", "non_fish")
        }
    print(counts)


if __name__ == "__main__":
    main()
