from __future__ import annotations

import pandas as pd
import pytest

from scripts.train_efficientnet import (
    CLASS_MAPPING,
    apply_split,
    fit_scalers,
    load_metadata,
)


def metadata_frame():
    rows = []
    for stage, label in CLASS_MAPPING.items():
        for index in range(1, 4):
            rows.append(
                {
                    "fish_id": f"{stage}_{index:03d}",
                    "class_name": stage,
                    "class_label": label,
                    "SL_cm": 10.0 + index,
                    "TL_cm": 12.0 + index,
                    "Weight_g": 100.0 + index,
                }
            )
    return pd.DataFrame(rows)


def test_metadata_contract_and_units_are_validated(tmp_path):
    path = tmp_path / "metadata.csv"
    metadata_frame().to_csv(path, index=False)

    loaded = load_metadata(path)

    assert tuple(loaded.sort_values("class_label").class_name.unique()) == tuple(CLASS_MAPPING)
    assert (loaded.SL_cm < loaded.TL_cm).all()


def test_group_split_never_leaks_fish_between_partitions():
    index = metadata_frame()
    assignments = {
        "train": {f"{stage}_001" for stage in CLASS_MAPPING},
        "validation": {f"{stage}_002" for stage in CLASS_MAPPING},
        "test": {f"{stage}_003" for stage in CLASS_MAPPING},
    }

    result = apply_split(index, assignments)

    split_sets = {split: set(group.fish_id) for split, group in result.groupby("split")}
    assert split_sets["train"].isdisjoint(split_sets["validation"])
    assert split_sets["train"].isdisjoint(split_sets["test"])
    assert split_sets["validation"].isdisjoint(split_sets["test"])


def test_scalers_are_fitted_from_training_rows():
    _, serialized = fit_scalers(metadata_frame())

    assert set(serialized) == {
        "standard_length_cm",
        "total_length_cm",
        "weight_g_log1p",
    }
    assert all(value["scale"] > 0 for value in serialized.values())


def test_invalid_class_mapping_is_rejected(tmp_path):
    frame = metadata_frame()
    frame.loc[0, "class_label"] = 2
    path = tmp_path / "bad.csv"
    frame.to_csv(path, index=False)

    with pytest.raises(ValueError, match="class labels"):
        load_metadata(path)
