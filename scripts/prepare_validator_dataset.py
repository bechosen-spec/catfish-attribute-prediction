"""Audit and prepare grouped data for the three-class image validator.

Raw data and generated manifests live under ``data/training`` (git-ignored).
The script never infers labels from arbitrary filenames: catfish labels come
from the owner-supplied stage/fish folder hierarchy, other-fish labels come
from named Fish4Knowledge species packages, and non-fish labels require an
explicit human-verified negative ``Fish`` label in Open Images.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
import re
import shutil
import urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Dict, Iterable, List, MutableMapping, Sequence

from PIL import Image, ImageOps, UnidentifiedImageError


SEED = 20261018
CLASS_NAMES = ("catfish", "other_fish", "non_fish")
FISH_MID = "/m/0ch_cf"
OPEN_IMAGES_LICENSE = "https://creativecommons.org/licenses/by/2.0/"
FISH4KNOWLEDGE_SPECIES = {
    "fish_11": "Abudefduf vaigiensis",
    "fish_12": "Canthigaster valentini",
    "fish_13": "Pomacentrus moluccensis",
    "fish_14": "Zebrasoma scopas",
    "fish_16": "Lutjanus fulvus",
}
FISH4KNOWLEDGE_LICENSE = (
    "Permission granted to copy, use, modify, or distribute with retained "
    "copyright notice and source acknowledgement"
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--download-open-images", action="store_true")
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--seed", type=int, default=SEED)
    return parser.parse_args()


def _read_csv(path: Path) -> List[dict]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


def _write_csv(path: Path, rows: Sequence[dict], fieldnames: Sequence[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def select_open_images(source: Path) -> List[dict]:
    labels = _read_csv(source / "validation-human-labels.csv")
    negative_ids = {
        row["ImageID"]
        for row in labels
        if row["LabelName"] == FISH_MID
        and float(row["Confidence"]) == 0.0
        and "verification" in row["Source"]
    }
    positive_labels: MutableMapping[str, List[str]] = defaultdict(list)
    with (source / "class-descriptions-boxable.csv").open(
        newline="", encoding="utf-8-sig"
    ) as handle:
        class_names = {mid: display_name for mid, display_name in csv.reader(handle)}
    for row in labels:
        if row["ImageID"] in negative_ids and float(row["Confidence"]) == 1.0:
            positive_labels[row["ImageID"]].append(
                class_names.get(row["LabelName"], row["LabelName"])
            )

    selected = []
    for row in _read_csv(source / "validation-images-with-rotation.csv"):
        if row["ImageID"] not in negative_ids:
            continue
        if row["License"] != OPEN_IMAGES_LICENSE:
            continue
        url = row["Thumbnail300KURL"] or row["OriginalURL"]
        selected.append(
            {
                **row,
                "DownloadURL": url,
                "PositiveLabels": "|".join(sorted(positive_labels[row["ImageID"]])),
            }
        )
    return sorted(selected, key=lambda row: row["ImageID"])


def _download_one(row: dict, destination: Path) -> Path:
    target = destination / f'{row["ImageID"]}.jpg'
    if target.exists() and target.stat().st_size:
        return target
    temporary = target.with_suffix(".part")
    urls = (
        row["DownloadURL"],
        f'https://open-images-dataset.s3.amazonaws.com/validation/{row["ImageID"]}.jpg',
    )
    errors = []
    for url in urls:
        try:
            request = urllib.request.Request(
                url, headers={"User-Agent": "catfish-validator-dataset/1.0"}
            )
            with urllib.request.urlopen(request, timeout=45) as response, temporary.open("wb") as out:
                shutil.copyfileobj(response, out)
            break
        except Exception as exc:
            errors.append(f"{url}: {type(exc).__name__}: {exc}")
    else:
        raise RuntimeError("; ".join(errors))
    temporary.replace(target)
    return target


def download_open_images(rows: Sequence[dict], destination: Path, workers: int) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    errors = []
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {executor.submit(_download_one, row, destination): row for row in rows}
        for future in as_completed(futures):
            try:
                future.result()
            except Exception as exc:  # report all failed IDs together
                errors.append(f'{futures[future]["ImageID"]}: {type(exc).__name__}: {exc}')
    if errors:
        raise RuntimeError("Open Images downloads failed:\n" + "\n".join(errors))


def _dhash(image: Image.Image) -> str:
    pixels = list(image.convert("L").resize((9, 8), Image.Resampling.LANCZOS).getdata())
    bits = [pixels[row * 9 + col] > pixels[row * 9 + col + 1] for row in range(8) for col in range(8)]
    value = sum(int(bit) << index for index, bit in enumerate(bits))
    return f"{value:016x}"


def inspect_image(path: Path) -> dict:
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    try:
        with Image.open(path) as probe:
            probe.verify()
        with Image.open(path) as source:
            source.load()
            oriented = ImageOps.exif_transpose(source)
            bands = oriented.getbands()
            alpha_fraction = 0.0
            if "A" in bands:
                alpha = oriented.getchannel("A")
                histogram = alpha.histogram()
                alpha_fraction = 1.0 - (histogram[255] / float(oriented.width * oriented.height))
            return {
                "sha256": digest,
                "dhash": _dhash(oriented),
                "width": oriented.width,
                "height": oriented.height,
                "mode": oriented.mode,
                "alpha_fraction": f"{alpha_fraction:.6f}",
            }
    except (OSError, SyntaxError, UnidentifiedImageError, ValueError) as exc:
        raise ValueError(f"Invalid image {path}: {exc}") from exc


def catfish_rows(root: Path) -> List[dict]:
    base = root / "data/training/source/catfish_dataset/fish"
    rows = []
    for path in sorted(base.glob("*/*/*")):
        if path.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
            continue
        stage, fish_id = path.parent.parent.name, path.parent.name
        if stage not in {"fingerling", "juvenile", "adult"}:
            raise ValueError(f"Unexpected catfish stage folder: {stage}")
        rows.append(
            {
                "path": str(path.relative_to(root)),
                "class_name": "catfish",
                "class_index": 0,
                "group_id": f"catfish:{fish_id}",
                "stratum": f"catfish:{stage}",
                "source": "project_owner_collection",
                "source_detail": stage,
                "species": "catfish (owner-provided label; exact taxon not documented)",
                "stage": stage,
                "license": "Owner supplied for this project; distribution terms not documented",
                "attribution": "Project owner collection",
                "source_url": "",
                "mask_path": "",
                "rotation": "0",
                **inspect_image(path),
            }
        )
    return rows


def other_fish_rows(root: Path, seed: int) -> List[dict]:
    base = root / "data/training/source/fish4knowledge/extracted"
    by_group: MutableMapping[str, List[Path]] = defaultdict(list)
    metadata: Dict[str, tuple] = {}
    pattern = re.compile(r"fish_(\d+)_(\d+)\.png$", re.IGNORECASE)
    for package, species in FISH4KNOWLEDGE_SPECIES.items():
        for path in sorted((base / package).glob("*.png")):
            match = pattern.fullmatch(path.name)
            if not match:
                raise ValueError(f"Unexpected Fish4Knowledge filename: {path.name}")
            trajectory = match.group(1)
            group_id = f"fish4knowledge:{package}:{trajectory}"
            by_group[group_id].append(path)
            metadata[group_id] = (package, species)

    selected = []
    for group_id, paths in sorted(by_group.items()):
        rng = random.Random(f"{seed}:{group_id}")
        paths = paths.copy()
        rng.shuffle(paths)
        for path in sorted(paths[:3]):
            package, species = metadata[group_id]
            mask_name = path.name.replace("fish_", "mask_", 1)
            mask_path = root / "data/training/source/fish4knowledge/masks" / package.replace(
                "fish_", "mask_", 1
            ) / mask_name
            if not mask_path.exists():
                raise FileNotFoundError(f"Missing Fish4Knowledge mask: {mask_path}")
            selected.append(
                {
                    "path": str(path.relative_to(root)),
                    "class_name": "other_fish",
                    "class_index": 1,
                    "group_id": group_id,
                    "stratum": f"other_fish:{package}",
                    "source": "Fish4Knowledge",
                    "source_detail": package,
                    "species": species,
                    "stage": "",
                    "license": FISH4KNOWLEDGE_LICENSE,
                    "attribution": "Fish4Knowledge project; Robert B. Fisher et al.",
                    "source_url": "https://groups.inf.ed.ac.uk/vision/DATASETS/FISH4KNOWLEDGE/WEBSITE/GROUNDTRUTH/RECOG/",
                    "mask_path": str(mask_path.relative_to(root)),
                    "rotation": "0",
                    **inspect_image(path),
                }
            )
    return selected


def non_fish_rows(root: Path, selection: Sequence[dict]) -> List[dict]:
    base = root / "data/training/source/open_images/non_fish"
    by_id = {row["ImageID"]: row for row in selection}
    rows = []
    for image_id, item in sorted(by_id.items()):
        path = base / f"{image_id}.jpg"
        if not path.exists():
            raise FileNotFoundError(f"Missing Open Images download: {path}")
        rows.append(
            {
                "path": str(path.relative_to(root)),
                "class_name": "non_fish",
                "class_index": 2,
                "group_id": f"openimages:{image_id}",
                "stratum": "non_fish:openimages_fish_negative",
                "source": "Open Images V7 validation",
                "source_detail": item["PositiveLabels"],
                "species": "",
                "stage": "",
                "license": item["License"],
                "attribution": f'{item["Author"]} — {item["Title"]}',
                "source_url": item["OriginalLandingURL"],
                "mask_path": "",
                "rotation": item["Rotation"] or "0",
                **inspect_image(path),
            }
        )
    return rows


def remove_exact_duplicates(rows: Sequence[dict]) -> tuple[List[dict], List[dict]]:
    kept, removed = [], []
    seen: Dict[tuple, dict] = {}
    for row in sorted(rows, key=lambda value: value["path"]):
        key = (row["class_name"], row["sha256"])
        if key in seen:
            removed.append({**row, "duplicate_of": seen[key]["path"]})
        else:
            seen[key] = row
            kept.append(row)
    hashes: MutableMapping[str, set] = defaultdict(set)
    for row in kept:
        hashes[row["sha256"]].add(row["class_name"])
    cross_class = {digest: classes for digest, classes in hashes.items() if len(classes) > 1}
    if cross_class:
        raise ValueError(f"Exact duplicate images cross classes: {cross_class}")
    return kept, removed


def assign_grouped_splits(rows: Sequence[dict], seed: int) -> List[dict]:
    groups_by_stratum: MutableMapping[str, List[str]] = defaultdict(list)
    for row in rows:
        groups_by_stratum[row["stratum"]].append(row["group_id"])
    assignment: Dict[str, str] = {}
    for stratum, values in sorted(groups_by_stratum.items()):
        groups = sorted(set(values))
        random.Random(f"{seed}:{stratum}").shuffle(groups)
        if len(groups) < 3:
            raise ValueError(f"At least three groups are required for {stratum}")
        test_count = max(1, round(len(groups) * 0.15))
        validation_count = max(1, round(len(groups) * 0.15))
        for group in groups[:test_count]:
            assignment[group] = "test"
        for group in groups[test_count : test_count + validation_count]:
            assignment[group] = "validation"
        for group in groups[test_count + validation_count :]:
            assignment[group] = "train"
    prepared = [{**row, "split": assignment[row["group_id"]]} for row in rows]
    leakage = defaultdict(set)
    for row in prepared:
        leakage[row["group_id"]].add(row["split"])
    if any(len(splits) != 1 for splits in leakage.values()):
        raise AssertionError("Group leakage detected")
    return prepared


def near_duplicate_candidates(rows: Sequence[dict], maximum_hamming: int = 4) -> List[dict]:
    """Return conservative dHash candidates; these are not duplicate assertions."""
    candidates = []
    for index, left in enumerate(rows):
        left_hash = int(left["dhash"], 16)
        for right in rows[index + 1 :]:
            if left["group_id"] == right["group_id"]:
                continue
            distance = bin(left_hash ^ int(right["dhash"], 16)).count("1")
            if distance <= maximum_hamming:
                candidates.append(
                    {
                        "path_a": left["path"],
                        "path_b": right["path"],
                        "group_a": left["group_id"],
                        "group_b": right["group_id"],
                        "split_a": left["split"],
                        "split_b": right["split"],
                        "dhash_hamming_distance": distance,
                        "status": "manual_visual_review_required",
                    }
                )
    return candidates


def build_audit(
    rows: Sequence[dict],
    removed: Sequence[dict],
    near_duplicates: Sequence[dict],
    archive_sha256: str,
    seed: int,
) -> dict:
    class_counts = Counter(row["class_name"] for row in rows)
    group_counts = {
        name: len({row["group_id"] for row in rows if row["class_name"] == name})
        for name in CLASS_NAMES
    }
    split_counts = {
        split: dict(Counter(row["class_name"] for row in rows if row["split"] == split))
        for split in ("train", "validation", "test")
    }
    transparent_catfish = sum(
        float(row["alpha_fraction"]) > 0 for row in rows if row["class_name"] == "catfish"
    )
    return {
        "seed": seed,
        "class_order": list(CLASS_NAMES),
        "owner_archive_sha256": archive_sha256,
        "images": len(rows),
        "class_images": dict(class_counts),
        "class_groups": group_counts,
        "split_class_images": split_counts,
        "exact_duplicates_removed": len(removed),
        "near_duplicate_candidates_dhash_hamming_lte_4": len(near_duplicates),
        "cross_split_near_duplicate_candidates": sum(
            row["split_a"] != row["split_b"] for row in near_duplicates
        ),
        "transparent_catfish_images": transparent_catfish,
        "group_leakage": "PASS: every group occurs in exactly one split",
        "known_domain_limitations": [
            "Owner catfish images are segmented/cut-out views rather than representative farm uploads.",
            "Fish4Knowledge other-fish images are cropped tropical underwater video frames.",
            "Open Images non-fish examples are general photographs, not a complete farm-scene corpus.",
            "No independent real-world catfish upload set is available for a deployment claim.",
        ],
    }


def main() -> None:
    args = parse_args()
    root = args.root.resolve()
    open_images = root / "data/training/source/open_images"
    selection = select_open_images(open_images)
    selection_fields = list(selection[0]) if selection else []
    _write_csv(open_images / "open_images_selection.csv", selection, selection_fields)
    if args.download_open_images:
        download_open_images(selection, open_images / "non_fish", args.workers)

    rows = catfish_rows(root) + other_fish_rows(root, args.seed) + non_fish_rows(root, selection)
    rows, removed = remove_exact_duplicates(rows)
    rows = assign_grouped_splits(rows, args.seed)
    near_duplicates = near_duplicate_candidates(rows)
    output = root / "data/training/validator"
    fields = [
        "path", "class_name", "class_index", "split", "group_id", "stratum",
        "source", "source_detail", "species", "stage", "license", "attribution",
        "source_url", "mask_path", "rotation", "sha256", "dhash", "width", "height",
        "mode", "alpha_fraction",
    ]
    _write_csv(output / "manifest.csv", rows, fields)
    duplicate_fields = fields + ["duplicate_of"]
    _write_csv(output / "exact_duplicates_removed.csv", removed, duplicate_fields)
    near_duplicate_fields = [
        "path_a", "path_b", "group_a", "group_b", "split_a", "split_b",
        "dhash_hamming_distance", "status",
    ]
    _write_csv(output / "near_duplicate_candidates.csv", near_duplicates, near_duplicate_fields)
    archive = root / "data/training/source/catfish_dataset.zip"
    archive_sha256 = hashlib.sha256(archive.read_bytes()).hexdigest() if archive.exists() else ""
    audit = build_audit(rows, removed, near_duplicates, archive_sha256, args.seed)
    output.mkdir(parents=True, exist_ok=True)
    (output / "audit.json").write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(audit, indent=2))


if __name__ == "__main__":
    main()
