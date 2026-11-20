"""Construction and cached loading of the EfficientNetB0 multitask model."""

from __future__ import annotations

import hashlib
import json

import streamlit as st
from tensorflow.keras import layers
from tensorflow.keras.applications import EfficientNetB0
from tensorflow.keras.models import Model, load_model

from src.config import (
    CLASS_NAMES,
    CLASS_NAMES_PATH,
    MANIFEST_PATH,
    MODEL_PATH,
    PREPROCESSING_PATH,
    SCALERS_PATH,
)


class ModelLoadError(RuntimeError):
    """Raised when the trained catfish model cannot be constructed."""


def build_prediction_model(
    base_weights: str | None = "imagenet", *, augmentation: bool = False
) -> Model:
    """Build the shared-backbone architecture used by the training pipeline."""
    inputs = layers.Input((224, 224, 3), name="image_input")
    x = inputs
    if augmentation:
        x = layers.RandomFlip("horizontal", seed=42, name="aug_flip")(x)
        x = layers.RandomRotation(0.045, seed=43, name="aug_rotation")(x)
        x = layers.RandomTranslation(0.05, 0.05, seed=44, name="aug_translation")(x)
        x = layers.RandomZoom(0.08, 0.08, seed=45, name="aug_zoom")(x)
        x = layers.RandomContrast(0.08, seed=46, name="aug_contrast")(x)
    backbone = EfficientNetB0(
        include_top=False,
        weights=base_weights,
        input_shape=(224, 224, 3),
        name="efficientnetb0_backbone",
    )
    backbone.trainable = False
    x = backbone(x, training=False)
    x = layers.GlobalAveragePooling2D(name="head_global_average_pooling")(x)
    x = layers.BatchNormalization(name="head_batch_normalization")(x)
    x = layers.Dropout(0.35, name="head_dropout")(x)
    x = layers.Dense(192, activation="swish", name="head_dense")(x)
    class_output = layers.Dense(
        3, activation="softmax", dtype="float32", name="class_output"
    )(layers.Dropout(0.2, name="class_dropout")(x))
    outputs = [class_output]
    for output_name in ("sl_output", "tl_output", "weight_output"):
        branch = layers.Dense(64, activation="swish", name=f"{output_name}_dense")(x)
        outputs.append(
            layers.Dense(1, dtype="float32", name=output_name)(branch)
        )
    return Model(inputs, outputs, name="catfish_efficientnetb0_multitask")


def _read_json(path):
    try:
        with path.open(encoding="utf-8") as source:
            return json.load(source)
    except (OSError, json.JSONDecodeError) as exc:
        raise ModelLoadError(
            f"Required EfficientNetB0 artefact is unreadable: {path.name}"
        ) from exc


def _load_artifacts() -> tuple[list[str], dict]:
    required = (
        MODEL_PATH,
        CLASS_NAMES_PATH,
        SCALERS_PATH,
        PREPROCESSING_PATH,
        MANIFEST_PATH,
    )
    missing = [path.name for path in required if not path.is_file()]
    if missing:
        raise ModelLoadError(
            "EfficientNetB0 deployment bundle is incomplete. Missing: "
            + ", ".join(missing)
        )
    names = _read_json(CLASS_NAMES_PATH)
    scalers = _read_json(SCALERS_PATH)
    preprocessing = _read_json(PREPROCESSING_PATH)
    manifest = _read_json(MANIFEST_PATH)
    if names != list(CLASS_NAMES):
        raise ModelLoadError("EfficientNetB0 class mapping is incompatible with the application.")
    expected_preprocessing = {
        "input_size": [224, 224],
        "resize": "resize_with_pad",
        "colour_mode": "RGB",
        "input_range": "0..255",
        "backbone_preprocessing": "EfficientNetB0 internal",
    }
    if any(preprocessing.get(key) != value for key, value in expected_preprocessing.items()):
        raise ModelLoadError("EfficientNetB0 preprocessing metadata is incompatible.")
    required_scalers = {"standard_length_cm", "total_length_cm", "weight_g_log1p"}
    if set(scalers) != required_scalers or any(
        set(scalers[name]) != {"mean", "scale"} for name in required_scalers
    ):
        raise ModelLoadError("EfficientNetB0 biometric scaler metadata is incomplete.")
    expected_digest = manifest.get("model_sha256")
    actual_digest = hashlib.sha256(MODEL_PATH.read_bytes()).hexdigest()
    if not isinstance(expected_digest, str) or actual_digest != expected_digest:
        raise ModelLoadError("EfficientNetB0 model checksum verification failed.")
    companion_checksums = manifest.get("companion_sha256", {})
    companions = (CLASS_NAMES_PATH, SCALERS_PATH, PREPROCESSING_PATH)
    if any(
        companion_checksums.get(path.name)
        != hashlib.sha256(path.read_bytes()).hexdigest()
        for path in companions
    ):
        raise ModelLoadError("EfficientNetB0 companion artefact checksum verification failed.")
    return names, scalers


@st.cache_resource(show_spinner=False)
def load_prediction_model() -> Model:
    """Load and cache the verified complete model; never train at app startup."""
    try:
        names, scalers = _load_artifacts()
        model = load_model(MODEL_PATH, compile=False)
        if list(model.output_names) != [
            "class_output",
            "sl_output",
            "tl_output",
            "weight_output",
        ]:
            raise ValueError("unexpected output names")
        if tuple(model.input_shape[1:]) != (224, 224, 3):
            raise ValueError("unexpected input shape")
        model._catfish_class_names = tuple(names)
        model._catfish_scalers = scalers
        return model
    except Exception as exc:
        if isinstance(exc, ModelLoadError):
            raise
        raise ModelLoadError(
            "The EfficientNetB0 model is corrupted or incompatible."
        ) from exc
