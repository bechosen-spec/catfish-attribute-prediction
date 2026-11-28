"""Fetch the documented public sources used by the validator experiment.

The owner archive is never fetched from a guessed location: pass it explicitly
with ``--catfish-archive``. Public downloads are written beneath the git-ignored
``data/training/source`` tree and verified before extraction where the publisher
provides checksums.
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import tarfile
import urllib.request
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
FISH4_BASE = (
    "https://groups.inf.ed.ac.uk/vision/DATASETS/FISH4KNOWLEDGE/WEBSITE/"
    "GROUNDTRUTH/RECOG/Archive"
)
FISH4_PACKAGES = (11, 12, 13, 14, 16)
OPEN_IMAGES_FILES = {
    "validation-human-labels.csv": "https://storage.googleapis.com/openimages/v7/oidv7-val-annotations-human-imagelabels.csv",
    "class-descriptions-boxable.csv": "https://storage.googleapis.com/openimages/v7/oidv7-class-descriptions.csv",
    "validation-images-with-rotation.csv": "https://storage.googleapis.com/openimages/2018_04/validation/validation-images-with-rotation.csv",
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--catfish-archive", type=Path)
    return parser.parse_args()


def download(url: str, target: Path) -> None:
    if target.exists() and target.stat().st_size:
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": "catfish-validator-dataset/1.0"})
    with urllib.request.urlopen(request, timeout=120) as response, temporary.open("wb") as handle:
        shutil.copyfileobj(response, handle)
    temporary.replace(target)


def md5(path: Path) -> str:
    digest = hashlib.md5()  # Publisher supplies MD5 for corruption detection.
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_extract_tar(archive: Path, destination: Path) -> None:
    destination_resolved = destination.resolve()
    with tarfile.open(archive) as source:
        for member in source.getmembers():
            if member.issym() or member.islnk():
                raise ValueError(f"Archive links are not permitted: {member.name}")
            member_path = (destination / member.name).resolve()
            if destination_resolved not in member_path.parents and member_path != destination_resolved:
                raise ValueError(f"Unsafe tar member: {member.name}")
        source.extractall(destination)


def safe_extract_zip(archive: Path, destination: Path) -> None:
    destination_resolved = destination.resolve()
    with zipfile.ZipFile(archive) as source:
        for member in source.infolist():
            if ((member.external_attr >> 16) & 0o170000) == 0o120000:
                raise ValueError(f"Archive links are not permitted: {member.filename}")
            member_path = (destination / member.filename).resolve()
            if destination_resolved not in member_path.parents and member_path != destination_resolved:
                raise ValueError(f"Unsafe zip member: {member.filename}")
        source.extractall(destination)


def fetch_fish4knowledge(source_root: Path) -> None:
    destination = source_root / "fish4knowledge"
    for package in FISH4_PACKAGES:
        for kind, remote_dir, extracted_dir in (
            ("fish", "fish_image", destination / "extracted"),
            ("mask", "mask_image", destination / "masks"),
        ):
            stem = f"{kind}_{package:02d}"
            archive = destination / f"{stem}.tar"
            checksum = destination / f"{stem}.md5"
            download(f"{FISH4_BASE}/{remote_dir}/{stem}.tar", archive)
            download(f"{FISH4_BASE}/{remote_dir}/{stem}.md5", checksum)
            expected = checksum.read_text(encoding="utf-8").split()[0].lower()
            actual = md5(archive)
            if actual != expected:
                raise ValueError(f"Checksum mismatch for {archive}: {actual} != {expected}")
            if not (extracted_dir / stem).is_dir():
                extracted_dir.mkdir(parents=True, exist_ok=True)
                safe_extract_tar(archive, extracted_dir)


def fetch_open_images(source_root: Path) -> None:
    destination = source_root / "open_images"
    for filename, url in OPEN_IMAGES_FILES.items():
        download(url, destination / filename)


def install_owner_archive(source_root: Path, archive: Path) -> None:
    if not archive.is_file():
        raise FileNotFoundError(archive)
    destination = source_root / "catfish_dataset.zip"
    destination.parent.mkdir(parents=True, exist_ok=True)
    if archive.resolve() != destination.resolve():
        shutil.copy2(archive, destination)
    safe_extract_zip(destination, source_root)


def main() -> None:
    args = parse_args()
    source_root = args.root.resolve() / "data/training/source"
    if args.catfish_archive:
        install_owner_archive(source_root, args.catfish_archive.resolve())
    fetch_fish4knowledge(source_root)
    fetch_open_images(source_root)
    print(f"Validator sources are available under {source_root}")


if __name__ == "__main__":
    main()
