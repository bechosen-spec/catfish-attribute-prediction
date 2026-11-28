"""Train and evaluate the experimental three-class catfish validator.

The final test split is instantiated only after training and validation-based
threshold selection.  Release criteria are read from a versioned configuration
that must exist before this script runs.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import random
import statistics
import time
from collections import Counter
from pathlib import Path
from typing import Sequence

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")

import numpy as np
import tensorflow as tf
from tensorflow import keras


ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config/validator_training_v0.1.0.json"
MANIFEST_PATH = ROOT / "data/training/validator/materialized_manifest.csv"
ARTIFACT_DIR = ROOT / "artifacts/catfish_validator/v0.1.0-experimental"
CHECKPOINT_DIR = ROOT / "data/training/checkpoints/catfish_validator_v0.1.0"
MODEL_CACHE_DIR = Path(os.getenv("CATFISH_MODEL_CACHE_DIR", Path.home() / ".keras"))
IMAGENET_WEIGHTS = Path(
    os.getenv(
        "CATFISH_MOBILENET_WEIGHTS_PATH",
        MODEL_CACHE_DIR / "models/mobilenet_v2_weights_tf_dim_ordering_tf_kernels_1.0_224.h5",
    )
)
IMAGENET_WEIGHTS_SHA256 = "3e195a2857356cfc092cbbb460beb2a5bce279015d7792598b8d3d9e451902e3"
CLASS_NAMES = ("catfish", "other_fish", "non_fish")
FISH_LABELS = {
    "tench", "goldfish", "great_white_shark", "tiger_shark", "hammerhead",
    "electric_ray", "stingray", "barracouta", "eel", "coho", "rock_beauty",
    "anemone_fish", "sturgeon", "gar", "lionfish", "puffer",
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_rows() -> list[dict]:
    with MANIFEST_PATH.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def dataset(rows: Sequence[dict], batch_size: int, training: bool, seed: int):
    paths = [str(ROOT / row["path"]) for row in rows]
    labels = [int(row["class_index"]) for row in rows]
    result = tf.data.Dataset.from_tensor_slices((paths, labels))
    if training:
        result = result.shuffle(len(rows), seed=seed, reshuffle_each_iteration=True)

    def load(path, label):
        image = tf.io.decode_jpeg(tf.io.read_file(path), channels=3)
        image = tf.image.resize(image, (224, 224), antialias=True)
        return tf.cast(image, tf.float32), label

    options = tf.data.Options()
    options.experimental_deterministic = True
    return (
        result.map(load, num_parallel_calls=tf.data.AUTOTUNE)
        .batch(batch_size)
        .with_options(options)
        .prefetch(tf.data.AUTOTUNE)
    )


def build_model(seed: int) -> keras.Model:
    full = keras.applications.MobileNetV2(
        include_top=True, weights=str(IMAGENET_WEIGHTS), input_shape=(224, 224, 3)
    )
    backbone = keras.Model(full.input, full.get_layer("out_relu").output, name="mobilenet_v2")
    backbone.trainable = False
    inputs = keras.Input((224, 224, 3), name="image")
    augmentation = keras.Sequential(
        [
            keras.layers.RandomFlip("horizontal", seed=seed),
            keras.layers.RandomRotation(0.04, fill_mode="reflect", seed=seed + 1),
            keras.layers.RandomZoom(0.10, fill_mode="reflect", seed=seed + 2),
            keras.layers.RandomContrast(0.12, seed=seed + 3),
        ],
        name="training_augmentation",
    )
    x = augmentation(inputs)
    x = keras.applications.mobilenet_v2.preprocess_input(x)
    x = backbone(x, training=False)
    x = keras.layers.GlobalAveragePooling2D()(x)
    x = keras.layers.Dropout(0.30, seed=seed + 4)(x)
    outputs = keras.layers.Dense(3, activation="softmax", name="class_probabilities")(x)
    return keras.Model(inputs, outputs, name="catfish_three_class_validator")


def compile_model(model: keras.Model, learning_rate: float) -> None:
    model.compile(
        optimizer=keras.optimizers.Adam(learning_rate),
        loss="sparse_categorical_crossentropy",
        metrics=[keras.metrics.SparseCategoricalAccuracy(name="accuracy")],
    )


def class_weights(rows: Sequence[dict]) -> dict[int, float]:
    counts = Counter(int(row["class_index"]) for row in rows)
    total = len(rows)
    return {index: total / (len(CLASS_NAMES) * count) for index, count in counts.items()}


def predictions(model: keras.Model, rows: Sequence[dict], batch_size: int) -> np.ndarray:
    ds = dataset(rows, batch_size, training=False, seed=0)
    return np.asarray(model.predict(ds, verbose=1), dtype=np.float64)


def threshold_labels(probabilities: np.ndarray, threshold: float) -> np.ndarray:
    rejected = np.argmax(probabilities[:, 1:], axis=1) + 1
    return np.where(probabilities[:, 0] >= threshold, 0, rejected)


def metric_report(true: np.ndarray, predicted: np.ndarray) -> dict:
    matrix = np.zeros((3, 3), dtype=int)
    for actual, result in zip(true, predicted):
        matrix[int(actual), int(result)] += 1
    per_class = {}
    f1_values = []
    for index, name in enumerate(CLASS_NAMES):
        tp = int(matrix[index, index])
        fp = int(matrix[:, index].sum() - tp)
        fn = int(matrix[index, :].sum() - tp)
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        f1_values.append(f1)
        per_class[name] = {"precision": precision, "recall": recall, "f1": f1, "support": int(matrix[index].sum())}
    return {
        "confusion_matrix_rows_actual_columns_predicted": matrix.tolist(),
        "per_class": per_class,
        "macro_f1": float(np.mean(f1_values)),
        "accuracy": float(np.trace(matrix) / matrix.sum()),
        "catfish_false_rejection_rate": float(1 - per_class["catfish"]["recall"]),
        "other_fish_false_acceptance_rate": float(matrix[1, 0] / max(1, matrix[1].sum())),
        "non_fish_false_acceptance_rate": float(matrix[2, 0] / max(1, matrix[2].sum())),
    }


def choose_threshold(true: np.ndarray, probabilities: np.ndarray, criteria: dict) -> tuple[float, dict]:
    candidates = []
    for threshold in np.arange(0.30, 0.951, 0.01):
        report = metric_report(true, threshold_labels(probabilities, float(threshold)))
        eligible = (
            report["other_fish_false_acceptance_rate"] <= criteria["other_fish_false_acceptance_max"]
            and report["non_fish_false_acceptance_rate"] <= criteria["non_fish_false_acceptance_max"]
        )
        candidates.append((eligible, report["macro_f1"], report["per_class"]["catfish"]["recall"], -float(threshold), report))
    eligible = [item for item in candidates if item[0]]
    selected = max(eligible or candidates, key=lambda item: item[1:4])
    return -selected[3], selected[4]


def cpu_latency(model: keras.Model, rows: Sequence[dict], limit: int = 50) -> dict:
    samples = []
    for row in rows[:limit]:
        image = tf.io.decode_jpeg(tf.io.read_file(str(ROOT / row["path"])), channels=3)
        image = tf.cast(tf.expand_dims(image, 0), tf.float32)
        model(image, training=False)  # warm cache/path once per input
        start = time.perf_counter()
        model(image, training=False)
        samples.append((time.perf_counter() - start) * 1000)
    return {
        "device": "CPU",
        "samples": len(samples),
        "median_ms": statistics.median(samples),
        "p95_ms": float(np.percentile(samples, 95)),
    }


def existing_validator_comparison(rows: Sequence[dict], batch_size: int) -> dict:
    imagenet_model = keras.applications.MobileNetV2(
        include_top=True, weights=str(IMAGENET_WEIGHTS), input_shape=(224, 224, 3)
    )
    inputs = keras.Input((224, 224, 3))
    model = keras.Model(
        inputs,
        imagenet_model(keras.applications.mobilenet_v2.preprocess_input(inputs)),
    )
    probs = predictions(model, rows, batch_size)
    labels_path = Path.home() / ".keras/models/imagenet_class_index.json"
    labels = json.loads(labels_path.read_text(encoding="utf-8"))
    accepted = []
    for row in probs:
        indexes = np.argsort(row)[-10:][::-1]
        decoded = [(labels[str(int(index))][1].lower().replace(" ", "_"), float(row[index])) for index in indexes]
        matches = [(name, score) for name, score in decoded if name in FISH_LABELS]
        fish_total = sum(score for _, score in matches)
        best = max((score for _, score in matches), default=0.0)
        accepted.append(decoded[0][0] in FISH_LABELS and best >= 0.08 and fish_total >= 0.12)
    true = np.asarray([int(row["class_index"]) for row in rows])
    accepted = np.asarray(accepted)
    return {
        "catfish_acceptance_rate": float(np.mean(accepted[true == 0])),
        "other_fish_false_acceptance_rate": float(np.mean(accepted[true == 1])),
        "non_fish_false_acceptance_rate": float(np.mean(accepted[true == 2])),
        "note": "Existing ImageNet validator is binary fish-presence logic and has no catfish class.",
    }


def main() -> None:
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    seed = int(config["seed"])
    random.seed(seed)
    np.random.seed(seed)
    tf.keras.utils.set_random_seed(seed)
    tf.config.experimental.enable_op_determinism()
    if not IMAGENET_WEIGHTS.is_file():
        raise FileNotFoundError(f"Verified pretrained weights are unavailable: {IMAGENET_WEIGHTS}")
    if sha256(IMAGENET_WEIGHTS) != IMAGENET_WEIGHTS_SHA256:
        raise ValueError("MobileNetV2 pretrained weights failed the SHA-256 integrity check")
    rows = read_rows()
    train_rows = [row for row in rows if row["split"] == "train"]
    validation_rows = [row for row in rows if row["split"] == "validation"]
    batch_size = int(config["batch_size"])
    train_ds = dataset(train_rows, batch_size, training=True, seed=seed)
    validation_ds = dataset(validation_rows, batch_size, training=False, seed=seed)
    CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)

    model = build_model(seed)
    compile_model(model, float(config["head_learning_rate"]))
    callbacks = [
        keras.callbacks.EarlyStopping(monitor="val_loss", patience=int(config["early_stopping_patience"]), restore_best_weights=True),
        keras.callbacks.ModelCheckpoint(CHECKPOINT_DIR / "head.keras", monitor="val_loss", save_best_only=True),
        keras.callbacks.CSVLogger(ARTIFACT_DIR / "training_log.csv"),
    ]
    model.fit(
        train_ds,
        validation_data=validation_ds,
        epochs=int(config["head_epochs"]),
        class_weight=class_weights(train_rows),
        callbacks=callbacks,
        verbose=2,
    )

    head_model = keras.models.load_model(CHECKPOINT_DIR / "head.keras")
    head_loss = float(head_model.evaluate(validation_ds, verbose=0)[0])
    backbone = model.get_layer("mobilenet_v2")
    backbone.trainable = True
    for layer in backbone.layers[:-20]:
        layer.trainable = False
    for layer in backbone.layers[-20:]:
        if isinstance(layer, keras.layers.BatchNormalization):
            layer.trainable = False
    compile_model(model, float(config["fine_tune_learning_rate"]))
    fine_callbacks = [
        keras.callbacks.EarlyStopping(monitor="val_loss", patience=int(config["early_stopping_patience"]), restore_best_weights=True),
        keras.callbacks.ModelCheckpoint(CHECKPOINT_DIR / "fine.keras", monitor="val_loss", save_best_only=True),
        keras.callbacks.CSVLogger(ARTIFACT_DIR / "fine_tune_log.csv"),
    ]
    model.fit(
        train_ds,
        validation_data=validation_ds,
        epochs=int(config["fine_tune_epochs"]),
        class_weight=class_weights(train_rows),
        callbacks=fine_callbacks,
        verbose=2,
    )
    fine_model = keras.models.load_model(CHECKPOINT_DIR / "fine.keras")
    fine_loss = float(fine_model.evaluate(validation_ds, verbose=0)[0])
    selected_model = fine_model if fine_loss < head_loss else head_model

    validation_probabilities = predictions(selected_model, validation_rows, batch_size)
    validation_true = np.asarray([int(row["class_index"]) for row in validation_rows])
    criteria = config["release_criteria_defined_before_training"]
    threshold, validation_report = choose_threshold(validation_true, validation_probabilities, criteria)

    # The held-out set is loaded only after fitting and threshold selection.
    test_rows = [row for row in rows if row["split"] == "test"]
    test_probabilities = predictions(selected_model, test_rows, batch_size)
    test_true = np.asarray([int(row["class_index"]) for row in test_rows])
    test_predicted = threshold_labels(test_probabilities, threshold)
    test_report = metric_report(test_true, test_predicted)
    latency = cpu_latency(selected_model, test_rows)
    baseline = existing_validator_comparison(test_rows, batch_size)

    artifact = ARTIFACT_DIR / "model.keras"
    selected_model.save(artifact)
    supports = {name: int(np.sum(test_true == index)) for index, name in enumerate(CLASS_NAMES)}
    checks = {
        "macro_f1": test_report["macro_f1"] >= criteria["macro_f1_min"],
        "catfish_recall": test_report["per_class"]["catfish"]["recall"] >= criteria["catfish_recall_min"],
        "other_fish_false_acceptance": test_report["other_fish_false_acceptance_rate"] <= criteria["other_fish_false_acceptance_max"],
        "non_fish_false_acceptance": test_report["non_fish_false_acceptance_rate"] <= criteria["non_fish_false_acceptance_max"],
        "median_cpu_inference": latency["median_ms"] <= criteria["median_cpu_inference_ms_max"],
        "held_out_images_per_class": min(supports.values()) >= criteria["held_out_images_per_class_min"],
        "independent_representative_farm_upload_set": False,
        "cross_split_duplicate_candidates": False,
    }
    release_approved = all(checks.values())
    report = {
        "version": config["version"],
        "seed": seed,
        "architecture": "MobileNetV2 ImageNet backbone + global average pooling + dropout(0.30) + 3-way softmax",
        "selected_checkpoint_phase": "fine_tune" if selected_model is fine_model else "frozen_head",
        "validation_loss_by_phase": {"frozen_head": head_loss, "fine_tune": fine_loss},
        "class_order": list(CLASS_NAMES),
        "split_counts": {
            split: dict(Counter(row["class_name"] for row in rows if row["split"] == split))
            for split in ("train", "validation", "test")
        },
        "class_weights": class_weights(train_rows),
        "catfish_acceptance_threshold_selected_on_validation": threshold,
        "validation": validation_report,
        "held_out_test": test_report,
        "cpu_inference": latency,
        "existing_imagenet_validator_on_same_test": baseline,
        "release_criteria": criteria,
        "release_checks": checks,
        "release_approved": release_approved,
        "integration_status": "not activated" if not release_approved else "eligible for integration",
        "model_sha256": "written after model save",
    }
    report["model_sha256"] = sha256(artifact)
    (ARTIFACT_DIR / "evaluation.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    with (ARTIFACT_DIR / "test_predictions.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["path", "actual", "predicted", "p_catfish", "p_other_fish", "p_non_fish"])
        for row, predicted, probability in zip(test_rows, test_predicted, test_probabilities):
            writer.writerow([row["source_path"], row["class_name"], CLASS_NAMES[int(predicted)], *map(float, probability)])
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
