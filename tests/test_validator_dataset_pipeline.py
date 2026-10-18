import random

import numpy as np
import pytest
from PIL import Image

from scripts.materialize_validator_dataset import (
    IMAGE_SIZE,
    _composite,
    _white_background_alpha,
)
from scripts.prepare_validator_dataset import (
    assign_grouped_splits,
    near_duplicate_candidates,
    remove_exact_duplicates,
)


def _row(group, stratum="catfish:adult", digest=None, dhash="0000000000000000"):
    return {
        "path": f"{group}.png",
        "class_name": "catfish",
        "group_id": group,
        "stratum": stratum,
        "sha256": digest or group,
        "dhash": dhash,
    }


def test_grouped_split_is_reproducible_and_has_no_group_leakage():
    rows = []
    for index in range(12):
        rows.extend([_row(f"fish-{index}"), _row(f"fish-{index}")])
    first = assign_grouped_splits(rows, 123)
    second = assign_grouped_splits(rows, 123)
    assert [row["split"] for row in first] == [row["split"] for row in second]
    by_group = {}
    for row in first:
        by_group.setdefault(row["group_id"], set()).add(row["split"])
    assert all(len(splits) == 1 for splits in by_group.values())
    assert {row["split"] for row in first} == {"train", "validation", "test"}


def test_exact_duplicates_are_removed_but_cross_class_duplicates_fail():
    rows = [_row("a", digest="same"), _row("b", digest="same")]
    kept, removed = remove_exact_duplicates(rows)
    assert len(kept) == 1
    assert removed[0]["duplicate_of"] == "a.png"

    cross_class = [_row("a", digest="same"), {**_row("b", digest="same"), "class_name": "other_fish"}]
    with pytest.raises(ValueError, match="cross classes"):
        remove_exact_duplicates(cross_class)


def test_near_duplicate_candidates_ignore_images_in_the_same_group():
    rows = [
        {**_row("a", dhash="0000000000000000"), "split": "train"},
        {**_row("a", dhash="0000000000000001"), "path": "a2.png", "split": "train"},
        {**_row("b", dhash="0000000000000003"), "split": "test"},
    ]
    candidates = near_duplicate_candidates(rows, maximum_hamming=2)
    assert len(candidates) == 2
    assert all(item["group_a"] != item["group_b"] for item in candidates)


def test_white_background_alpha_and_composite_are_rgb_and_repeatable():
    cutout = Image.new("RGB", (20, 20), "white")
    pixels = np.asarray(cutout).copy()
    pixels[6:14, 4:16] = (20, 40, 60)
    cutout = Image.fromarray(pixels)
    alpha = _white_background_alpha(cutout)
    assert alpha.getpixel((0, 0)) == 0
    assert alpha.getpixel((8, 8)) > 200
    foreground = cutout.convert("RGBA")
    foreground.putalpha(alpha)
    background = Image.new("RGB", (300, 200), (10, 100, 30))
    first = _composite(foreground, background, random.Random(7))
    second = _composite(foreground, background, random.Random(7))
    assert first.mode == "RGB"
    assert first.size == (IMAGE_SIZE, IMAGE_SIZE)
    assert np.array_equal(np.asarray(first), np.asarray(second))
