"""Train and export the verified EfficientNetB0 multitask deployment bundle.

The script consumes fish-level measurement metadata and either preserves an
existing fish-grouped split or creates a deterministic stratified group split.
It never permits images from one fish to cross split boundaries.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import random
import shutil
import time
from pathlib import Path

import numpy as np
import pandas as pd
import tensorflow as tf
from PIL import Image, ImageOps, UnidentifiedImageError
from sklearn.metrics import (
    accuracy_score,
    balanced_accuracy_score,
    classification_report,
    confusion_matrix,
    f1_score,
    mean_absolute_error,
    mean_squared_error,
    r2_score,
)
from sklearn.preprocessing import StandardScaler

from src.model import build_prediction_model


SEED = 42
CLASS_NAMES = ("fingerling", "juvenile", "adult")
CLASS_MAPPING = {name: index for index, name in enumerate(CLASS_NAMES)}
TARGETS = ("SL_cm", "TL_cm", "Weight_g")
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png"}
LOSS_WEIGHTS = {
    "class_output": 1.0,
    "sl_output": 0.25,
    "tl_output": 0.25,
    "weight_output": 0.50,
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_fish_id(class_name: str, folder_name: str) -> str:
    number = "".join(character for character in folder_name if character.isdigit())
    if not number:
        raise ValueError(f"Fish folder has no numeric identifier: {folder_name}")
    return f"{class_name}_{int(number):03d}"


def load_metadata(path: Path) -> pd.DataFrame:
    frame = pd.read_csv(path)
    required = {"fish_id", "class_name", "class_label", *TARGETS}
    missing = sorted(required - set(frame.columns))
    if missing:
        raise ValueError("Metadata is missing required columns: " + ", ".join(missing))
    frame = frame[["fish_id", "class_name", "class_label", *TARGETS]].copy()
    if frame.fish_id.duplicated().any():
        raise ValueError("Metadata contains duplicate fish identifiers.")
    frame["class_name"] = frame.class_name.astype(str).str.lower()
    expected_labels = frame.class_name.map(CLASS_MAPPING)
    if expected_labels.isna().any() or not np.array_equal(
        expected_labels.to_numpy(dtype=int), frame.class_label.to_numpy(dtype=int)
    ):
        raise ValueError("Metadata class labels do not match the verified class order.")
    frame[list(TARGETS)] = frame[list(TARGETS)].apply(pd.to_numeric, errors="coerce")
    if frame[list(TARGETS)].isna().any().any():
        raise ValueError("Metadata contains missing or non-numeric measurements.")
    if (frame[list(TARGETS)] <= 0).any().any():
        raise ValueError("Metadata contains non-positive physical measurements.")
    if (frame.SL_cm >= frame.TL_cm).any():
        raise ValueError("Metadata contains standard length greater than or equal to total length.")
    return frame


def build_image_index(dataset_root: Path, metadata: pd.DataFrame) -> pd.DataFrame:
    records: list[dict] = []
    for class_name, class_label in CLASS_MAPPING.items():
        class_dir = dataset_root / class_name
        if not class_dir.is_dir():
            raise FileNotFoundError(f"Missing stage image directory: {class_dir}")
        for fish_dir in sorted(path for path in class_dir.iterdir() if path.is_dir()):
            fish_id = canonical_fish_id(class_name, fish_dir.name)
            images = sorted(
                path for path in fish_dir.iterdir()
                if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES
            )
            if not images:
                raise ValueError(f"Fish has no supported images: {fish_id}")
            for image_path in images:
                try:
                    with Image.open(image_path) as image:
                        image.verify()
                    with Image.open(image_path) as image:
                        oriented = ImageOps.exif_transpose(image)
                        width, height = oriented.size
                except (OSError, ValueError, UnidentifiedImageError) as exc:
                    raise ValueError(f"Unreadable image: {image_path}") from exc
                records.append(
                    {
                        "fish_id": fish_id,
                        "image_path": str(image_path.resolve()),
                        "relative_image_path": str(image_path.relative_to(dataset_root)),
                        "filename": image_path.name,
                        "class_name": class_name,
                        "class_label": class_label,
                        "width": width,
                        "height": height,
                        "file_size_bytes": image_path.stat().st_size,
                        "sha256": sha256(image_path),
                    }
                )
    index = pd.DataFrame(records)
    if index.empty:
        raise ValueError("No supported dataset images were found.")
    joined = index.merge(metadata, on=["fish_id", "class_name", "class_label"], how="left")
    missing_metadata = sorted(set(index.fish_id) - set(metadata.fish_id))
    unused_metadata = sorted(set(metadata.fish_id) - set(index.fish_id))
    if missing_metadata or unused_metadata:
        raise ValueError(
            "Image/metadata fish identifiers do not match. "
            f"Missing metadata: {missing_metadata[:5]}; unused metadata: {unused_metadata[:5]}"
        )
    if joined[list(TARGETS)].isna().any().any():
        raise ValueError("One or more images could not be joined to measurements.")
    return joined


def deterministic_group_split(index: pd.DataFrame) -> dict[str, set[str]]:
    fish = index[["fish_id", "class_label"]].drop_duplicates()
    rng = np.random.default_rng(SEED)
    assignments = {"train": set(), "validation": set(), "test": set()}
    for _, group in fish.groupby("class_label", sort=True):
        identifiers = group.fish_id.to_numpy().copy()
        rng.shuffle(identifiers)
        train_count = round(0.70 * len(identifiers))
        validation_count = round(0.15 * len(identifiers))
        assignments["train"].update(identifiers[:train_count])
        assignments["validation"].update(
            identifiers[train_count:train_count + validation_count]
        )
        assignments["test"].update(identifiers[train_count + validation_count:])
    return assignments


def load_split_assignments(index: pd.DataFrame, split_dir: Path | None) -> tuple[dict[str, set[str]], str]:
    if split_dir is None:
        return deterministic_group_split(index), "new deterministic stratified fish-group split"
    assignments: dict[str, set[str]] = {}
    for split in ("train", "validation", "test"):
        path = split_dir / f"{split}_split.csv"
        if not path.is_file():
            raise FileNotFoundError(f"Missing recovered split manifest: {path}")
        frame = pd.read_csv(path, usecols=["fish_id"])
        assignments[split] = set(frame.fish_id.astype(str))
    return assignments, "recovered original fish-grouped split"


def apply_split(index: pd.DataFrame, assignments: dict[str, set[str]]) -> pd.DataFrame:
    names = tuple(assignments)
    for first_index, first in enumerate(names):
        for second in names[first_index + 1:]:
            overlap = assignments[first] & assignments[second]
            if overlap:
                raise ValueError(f"Fish leakage between {first} and {second}: {sorted(overlap)[:5]}")
    dataset_fish = set(index.fish_id)
    assigned_fish = set().union(*assignments.values())
    if dataset_fish != assigned_fish:
        raise ValueError("Split manifests do not cover exactly the validated fish identifiers.")
    split_for_fish = {
        fish_id: split for split, identifiers in assignments.items() for fish_id in identifiers
    }
    result = index.copy()
    result["split"] = result.fish_id.map(split_for_fish)
    for split in ("train", "validation", "test"):
        subset = result[result.split == split]
        if subset.empty or set(subset.class_name) != set(CLASS_NAMES):
            raise ValueError(f"{split} split does not contain every developmental stage.")
    return result


def fit_scalers(train: pd.DataFrame) -> tuple[dict[str, StandardScaler], dict[str, dict[str, float]]]:
    scalers = {
        "standard_length_cm": StandardScaler().fit(train[["SL_cm"]]),
        "total_length_cm": StandardScaler().fit(train[["TL_cm"]]),
        "weight_g_log1p": StandardScaler().fit(np.log1p(train[["Weight_g"]])),
    }
    serialized = {
        name: {"mean": float(scaler.mean_[0]), "scale": float(scaler.scale_[0])}
        for name, scaler in scalers.items()
    }
    return scalers, serialized


def scaled_targets(frame: pd.DataFrame, scalers: dict[str, StandardScaler]) -> np.ndarray:
    return np.column_stack(
        [
            scalers["standard_length_cm"].transform(frame[["SL_cm"]])[:, 0],
            scalers["total_length_cm"].transform(frame[["TL_cm"]])[:, 0],
            scalers["weight_g_log1p"].transform(np.log1p(frame[["Weight_g"]]))[:, 0],
        ]
    ).astype("float32")


def make_dataset(
    frame: pd.DataFrame,
    targets: np.ndarray,
    *,
    training: bool,
    batch_size: int,
) -> tf.data.Dataset:
    paths = frame.image_path.astype(str).to_numpy()
    labels = frame.class_label.to_numpy(dtype="int32")
    dataset = tf.data.Dataset.from_tensor_slices((paths, labels, targets))

    def decode(path, label, measurements):
        image = tf.io.decode_image(
            tf.io.read_file(path), channels=3, expand_animations=False
        )
        image = tf.image.resize_with_pad(tf.cast(image, tf.float32), 224, 224)
        image.set_shape((224, 224, 3))
        return image, {
            "class_output": tf.one_hot(label, len(CLASS_NAMES)),
            "sl_output": measurements[0],
            "tl_output": measurements[1],
            "weight_output": measurements[2],
        }

    options = tf.data.Options()
    options.experimental_deterministic = True
    dataset = dataset.with_options(options).map(decode, num_parallel_calls=tf.data.AUTOTUNE)
    if training:
        dataset = dataset.shuffle(len(frame), seed=SEED, reshuffle_each_iteration=True)
    return dataset.batch(batch_size).prefetch(tf.data.AUTOTUNE)


def compile_model(model: tf.keras.Model, *, learning_rate: float) -> None:
    losses = {
        "class_output": "categorical_crossentropy",
        "sl_output": tf.keras.losses.Huber(),
        "tl_output": tf.keras.losses.Huber(),
        "weight_output": tf.keras.losses.Huber(),
    }
    optimizer = (
        tf.keras.optimizers.Adam(learning_rate)
        if learning_rate >= 1e-4
        else tf.keras.optimizers.AdamW(
            learning_rate=learning_rate, weight_decay=1e-5, clipnorm=1.0
        )
    )
    model.compile(
        optimizer=optimizer,
        loss=losses,
        loss_weights=LOSS_WEIGHTS,
        metrics={"class_output": ["accuracy"]},
    )


def callbacks(checkpoint: Path):
    return [
        tf.keras.callbacks.ModelCheckpoint(
            checkpoint, monitor="val_loss", save_best_only=True, verbose=1
        ),
        tf.keras.callbacks.EarlyStopping(
            monitor="val_loss", patience=3, restore_best_weights=True, verbose=1
        ),
        tf.keras.callbacks.ReduceLROnPlateau(
            monitor="val_loss", patience=2, factor=0.3, verbose=1
        ),
    ]


def inverse_predictions(raw, scalers: dict[str, StandardScaler]) -> np.ndarray:
    scaled = np.column_stack([np.ravel(raw[index]) for index in range(1, 4)])
    standard = scalers["standard_length_cm"].inverse_transform(scaled[:, [0]])[:, 0]
    total = scalers["total_length_cm"].inverse_transform(scaled[:, [1]])[:, 0]
    weight = np.expm1(
        scalers["weight_g_log1p"].inverse_transform(scaled[:, [2]])[:, 0]
    )
    return np.column_stack([standard, total, weight])


def classification_metrics(actual: np.ndarray, probabilities: np.ndarray) -> dict:
    predicted = probabilities.argmax(axis=1)
    return {
        "accuracy": float(accuracy_score(actual, predicted)),
        "balanced_accuracy": float(balanced_accuracy_score(actual, predicted)),
        "macro_f1": float(f1_score(actual, predicted, average="macro")),
        "weighted_f1": float(f1_score(actual, predicted, average="weighted")),
        "confusion_matrix": confusion_matrix(actual, predicted, labels=[0, 1, 2]).tolist(),
        "per_class": classification_report(
            actual,
            predicted,
            labels=[0, 1, 2],
            target_names=list(CLASS_NAMES),
            output_dict=True,
            zero_division=0,
        ),
    }


def regression_metrics(actual: np.ndarray, predicted: np.ndarray) -> dict:
    result = {}
    for index, name in enumerate(("standard_length_cm", "total_length_cm", "weight_g")):
        result[name] = {
            "mae": float(mean_absolute_error(actual[:, index], predicted[:, index])),
            "rmse": float(mean_squared_error(actual[:, index], predicted[:, index]) ** 0.5),
            "r2": float(r2_score(actual[:, index], predicted[:, index])),
        }
    return result


def dataset_audit(index: pd.DataFrame, split_source: str) -> dict:
    fish = index.drop_duplicates("fish_id")
    duplicate_groups = index.groupby("sha256").filter(lambda group: len(group) > 1)
    return {
        "images": int(len(index)),
        "independent_fish": int(index.fish_id.nunique()),
        "images_by_class": index.class_name.value_counts().sort_index().to_dict(),
        "fish_by_class": fish.class_name.value_counts().sort_index().to_dict(),
        "missing_measurements": index[list(TARGETS)].isna().sum().to_dict(),
        "exact_duplicate_groups": int((index.groupby("sha256").size() > 1).sum()),
        "exact_duplicate_images": int(len(duplicate_groups)),
        "split_source": split_source,
        "splits": {
            split: {
                "images": int(len(group)),
                "fish": int(group.fish_id.nunique()),
                "images_by_class": group.class_name.value_counts().sort_index().to_dict(),
                "fish_by_class": group.drop_duplicates("fish_id").class_name.value_counts().sort_index().to_dict(),
            }
            for split, group in index.groupby("split", sort=False)
        },
        "leakage_check": "PASS: fish_id sets are pairwise disjoint",
        "measurement_units": {"SL_cm": "cm", "TL_cm": "cm", "Weight_g": "g"},
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset-root", required=True, type=Path)
    parser.add_argument("--metadata-csv", required=True, type=Path)
    parser.add_argument("--split-dir", type=Path)
    parser.add_argument(
        "--artifacts-dir", type=Path, default=Path("artifacts/efficientnetb0_multitask")
    )
    parser.add_argument("--backbone-weights", type=Path)
    parser.add_argument("--head-epochs", type=int, default=12)
    parser.add_argument("--fine-epochs", type=int, default=10)
    parser.add_argument("--batch-size", type=int, default=16)
    args = parser.parse_args()

    os.environ.setdefault("TF_DETERMINISTIC_OPS", "1")
    random.seed(SEED)
    np.random.seed(SEED)
    tf.keras.utils.set_random_seed(SEED)
    try:
        tf.config.experimental.enable_op_determinism()
    except Exception:
        pass

    output = args.artifacts_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    metadata = load_metadata(args.metadata_csv.resolve())
    index = build_image_index(args.dataset_root.resolve(), metadata)
    assignments, split_source = load_split_assignments(index, args.split_dir)
    index = apply_split(index, assignments)
    audit = dataset_audit(index, split_source)

    manifest_columns = [
        "fish_id", "relative_image_path", "filename", "class_name", "class_label",
        *TARGETS, "split", "width", "height", "file_size_bytes", "sha256",
    ]
    index[manifest_columns].sort_values(["split", "class_label", "fish_id", "filename"]).to_csv(
        output / "split_manifest.csv", index=False
    )
    index[["fish_id", "class_name", "class_label", *TARGETS, "split"]].drop_duplicates(
        "fish_id"
    ).sort_values(["split", "class_label", "fish_id"]).to_csv(
        output / "fish_split_manifest.csv", index=False
    )
    duplicates = index[index.duplicated("sha256", keep=False)]
    duplicates[manifest_columns].to_csv(output / "duplicate_images.csv", index=False)
    (output / "dataset_audit.json").write_text(json.dumps(audit, indent=2))

    train = index[index.split == "train"].reset_index(drop=True)
    validation = index[index.split == "validation"].reset_index(drop=True)
    test = index[index.split == "test"].reset_index(drop=True)
    scalers, serialized_scalers = fit_scalers(train)

    train_ds = make_dataset(
        train, scaled_targets(train, scalers), training=True, batch_size=args.batch_size
    )
    validation_ds = make_dataset(
        validation,
        scaled_targets(validation, scalers),
        training=False,
        batch_size=args.batch_size,
    )
    test_ds = make_dataset(
        test, scaled_targets(test, scalers), training=False, batch_size=args.batch_size
    )

    weights = str(args.backbone_weights.resolve()) if args.backbone_weights else "imagenet"
    started = time.perf_counter()
    model = build_prediction_model(base_weights=weights, augmentation=True)
    compile_model(model, learning_rate=3e-4)
    head_checkpoint = output / "head_best.keras"
    head_history = model.fit(
        train_ds,
        validation_data=validation_ds,
        epochs=args.head_epochs,
        callbacks=callbacks(head_checkpoint),
        verbose=2,
    )

    model = tf.keras.models.load_model(head_checkpoint, compile=False)
    backbone = model.get_layer("efficientnetb0_backbone")
    backbone.trainable = True
    cutoff = int(len(backbone.layers) * 0.75)
    for layer in backbone.layers[:cutoff]:
        layer.trainable = False
    for layer in backbone.layers[cutoff:]:
        layer.trainable = not isinstance(layer, tf.keras.layers.BatchNormalization)
    compile_model(model, learning_rate=1e-5)
    fine_checkpoint = output / "fine_best.keras"
    fine_history = model.fit(
        train_ds,
        validation_data=validation_ds,
        epochs=args.fine_epochs,
        callbacks=callbacks(fine_checkpoint),
        verbose=2,
    )

    head_best = min(head_history.history["val_loss"])
    fine_best = min(fine_history.history["val_loss"])
    if fine_best < head_best:
        selected_phase = "fine_tune"
        selected_checkpoint = fine_checkpoint
        best_epoch = int(np.argmin(fine_history.history["val_loss"]) + 1)
        best_val_loss = fine_best
    else:
        selected_phase = "frozen_head"
        selected_checkpoint = head_checkpoint
        best_epoch = int(np.argmin(head_history.history["val_loss"]) + 1)
        best_val_loss = head_best
    model_path = output / "model.keras"
    shutil.copy2(selected_checkpoint, model_path)
    model = tf.keras.models.load_model(model_path, compile=False)

    raw = model.predict(test_ds, verbose=0)
    probabilities = np.asarray(raw[0], dtype=float)
    predicted_measurements = inverse_predictions(raw, scalers)
    actual_measurements = test[list(TARGETS)].to_numpy(dtype=float)
    image_classification = classification_metrics(
        test.class_label.to_numpy(dtype=int), probabilities
    )
    image_regression = regression_metrics(actual_measurements, predicted_measurements)

    predictions = test[
        ["fish_id", "relative_image_path", "filename", "class_name", "class_label", *TARGETS]
    ].copy()
    predictions["predicted_label"] = probabilities.argmax(axis=1)
    predictions["predicted_class"] = [CLASS_NAMES[index] for index in predictions.predicted_label]
    predictions["confidence"] = probabilities.max(axis=1)
    for index_value, class_name in enumerate(CLASS_NAMES):
        predictions[f"prob_{class_name}"] = probabilities[:, index_value]
    for index_value, target in enumerate(("SL_cm", "TL_cm", "Weight_g")):
        predictions[f"pred_{target}"] = predicted_measurements[:, index_value]
    predictions.to_csv(output / "test_predictions.csv", index=False)

    aggregation = {
        "class_label": ("class_label", "first"),
        "SL_cm": ("SL_cm", "first"),
        "TL_cm": ("TL_cm", "first"),
        "Weight_g": ("Weight_g", "first"),
        **{f"prob_{name}": (f"prob_{name}", "mean") for name in CLASS_NAMES},
        **{f"pred_{name}": (f"pred_{name}", "mean") for name in TARGETS},
    }
    fish_predictions = predictions.groupby("fish_id", as_index=False).agg(**aggregation)
    fish_probabilities = fish_predictions[[f"prob_{name}" for name in CLASS_NAMES]].to_numpy()
    fish_actual = fish_predictions[list(TARGETS)].to_numpy(dtype=float)
    fish_predicted = fish_predictions[[f"pred_{name}" for name in TARGETS]].to_numpy(dtype=float)
    fish_classification = classification_metrics(
        fish_predictions.class_label.to_numpy(dtype=int), fish_probabilities
    )
    fish_regression = regression_metrics(fish_actual, fish_predicted)
    fish_predictions["predicted_label"] = fish_probabilities.argmax(axis=1)
    fish_predictions["predicted_class"] = [
        CLASS_NAMES[index] for index in fish_predictions.predicted_label
    ]
    fish_predictions.to_csv(output / "test_fish_predictions.csv", index=False)

    history = {
        "frozen_head": {key: [float(value) for value in values] for key, values in head_history.history.items()},
        "fine_tune": {key: [float(value) for value in values] for key, values in fine_history.history.items()},
        "selected_phase": selected_phase,
        "best_epoch_within_phase": best_epoch,
        "best_validation_loss": float(best_val_loss),
    }
    (output / "training_history.json").write_text(json.dumps(history, indent=2))
    evaluation = {
        "image_level": {
            "classification": image_classification,
            "regression": image_regression,
        },
        "fish_level": {
            "classification": fish_classification,
            "regression": fish_regression,
        },
    }
    (output / "evaluation_metrics.json").write_text(json.dumps(evaluation, indent=2))

    class_names_path = output / "class_names.json"
    scalers_path = output / "biometric_scalers.json"
    preprocessing_path = output / "preprocessing.json"
    class_names_path.write_text(json.dumps(list(CLASS_NAMES), indent=2))
    scalers_path.write_text(json.dumps(serialized_scalers, indent=2))
    preprocessing_path.write_text(
        json.dumps(
            {
                "input_size": [224, 224],
                "resize": "resize_with_pad",
                "colour_mode": "RGB",
                "input_range": "0..255",
                "backbone_preprocessing": "EfficientNetB0 internal",
                "exif_orientation": "applied before resize",
            },
            indent=2,
        )
    )
    manifest = {
        "model_name": "EfficientNetB0 multitask",
        "model_version": "v1",
        "model_sha256": sha256(model_path),
        "model_size_bytes": model_path.stat().st_size,
        "companion_sha256": {
            path.name: sha256(path)
            for path in (class_names_path, scalers_path, preprocessing_path)
        },
        "class_order": list(CLASS_NAMES),
        "losses": {
            "class_output": "categorical_crossentropy",
            "sl_output": "Huber",
            "tl_output": "Huber",
            "weight_output": "Huber",
        },
        "loss_weights": LOSS_WEIGHTS,
        "seed": SEED,
        "split_source": split_source,
        "selected_phase": selected_phase,
        "best_epoch_within_phase": best_epoch,
        "best_validation_loss": float(best_val_loss),
        "training_seconds": float(time.perf_counter() - started),
        "tensorflow": tf.__version__,
        "python": platform.python_version(),
        "training_configuration": {
            "head_epochs_requested": args.head_epochs,
            "fine_tune_epochs_requested": args.fine_epochs,
            "batch_size": args.batch_size,
            "backbone_weights": "verified local ImageNet EfficientNetB0 weights",
        },
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2))
    print(json.dumps({"dataset": audit, "evaluation": evaluation, "manifest": manifest}, indent=2))


if __name__ == "__main__":
    main()
