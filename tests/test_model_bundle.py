from __future__ import annotations

import hashlib
import json

from src.config import (
    CLASS_NAMES_PATH,
    MANIFEST_PATH,
    MODEL_PATH,
    PREPROCESSING_PATH,
    SCALERS_PATH,
)
from src.model import load_prediction_model


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_deployment_bundle_checksums_and_model_contract():
    manifest = json.loads(MANIFEST_PATH.read_text())

    assert digest(MODEL_PATH) == manifest["model_sha256"]
    for path in (CLASS_NAMES_PATH, SCALERS_PATH, PREPROCESSING_PATH):
        assert digest(path) == manifest["companion_sha256"][path.name]

    load_prediction_model.clear()
    model = load_prediction_model()
    assert model.name == "catfish_efficientnetb0_multitask"
    assert model.output_names == [
        "class_output",
        "sl_output",
        "tl_output",
        "weight_output",
    ]
    assert tuple(model._catfish_class_names) == ("fingerling", "juvenile", "adult")
