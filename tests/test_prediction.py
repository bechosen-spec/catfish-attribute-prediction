import numpy as np
import pytest

import src.model as model_module
from src.config import MODEL_PATH
from src.model import ModelLoadError
from src.prediction import PredictionError, parse_outputs


def outputs(probabilities, standard=12.5, total=15.2, weight=210.0):
    return [
        np.asarray([probabilities], dtype=float),
        np.asarray([[standard]], dtype=float),
        np.asarray([[total]], dtype=float),
        np.asarray([[weight]], dtype=float),
    ]


def test_prediction_output_structure():
    result = parse_outputs(outputs([0.1, 0.7, 0.2]))
    assert result.growth_stage == "juvenile"
    assert result.confidence == pytest.approx(0.7)
    assert result.standard_length_cm == 12.5
    assert set(result.probabilities) == {"fingerling", "juvenile", "adult"}


@pytest.mark.parametrize(
    ("class_index", "expected_stage"),
    [(0, "fingerling"), (1, "juvenile"), (2, "adult")],
)
def test_checkpoint_class_index_contract(class_index, expected_stage):
    probabilities = np.zeros(3, dtype=float)
    probabilities[class_index] = 1.0
    result = parse_outputs(outputs(probabilities))
    assert result.growth_stage == expected_stage
    assert tuple(result.probabilities) == ("fingerling", "juvenile", "adult")


@pytest.mark.parametrize(
    "bad_outputs",
    [
        [np.array([[0.2, 0.8]]), np.array([[1.0]]), np.array([[2.0]]), np.array([[3.0]])],
        [np.array([[0.2, 0.3, 0.5]]), np.array([[1.0, 2.0]]), np.array([[2.0]]), np.array([[3.0]])],
        np.array([[1.0, 2.0, 3.0]]),
    ],
)
def test_bad_prediction_shapes_are_rejected(bad_outputs):
    with pytest.raises(PredictionError, match="unexpected"):
        parse_outputs(bad_outputs)


def test_negative_regression_output_is_not_displayed():
    with pytest.raises(PredictionError, match="negative"):
        parse_outputs(outputs([0.8, 0.1, 0.1], standard=-1.0))


def test_non_finite_output_is_rejected():
    with pytest.raises(PredictionError, match="invalid numeric"):
        parse_outputs(outputs([0.8, np.nan, 0.2]))


@pytest.mark.parametrize(
    "probabilities",
    [
        [-0.1, 0.6, 0.5],
        [0.2, 0.2, 0.2],
        [1.2, 0.0, -0.2],
    ],
)
def test_invalid_class_probabilities_are_rejected(probabilities):
    with pytest.raises(PredictionError, match="probabilit"):
        parse_outputs(outputs(probabilities))


def test_missing_bundle_is_reported(monkeypatch, tmp_path):
    model_module.load_prediction_model.clear()
    for name in (
        "MODEL_PATH",
        "CLASS_NAMES_PATH",
        "SCALERS_PATH",
        "PREPROCESSING_PATH",
        "MANIFEST_PATH",
    ):
        monkeypatch.setattr(model_module, name, tmp_path / name.lower())
    with pytest.raises(ModelLoadError, match="Missing"):
        model_module.load_prediction_model()


def test_deployment_contract_uses_efficientnet_not_inception():
    assert MODEL_PATH.name == "model.keras"
    assert "efficientnetb0_multitask" in str(MODEL_PATH.parent)
    assert "InceptionV3" not in model_module.__dict__


def test_training_scalers_are_inverted():
    scalers = {
        "standard_length_cm": {"mean": 10.0, "scale": 2.0},
        "total_length_cm": {"mean": 12.0, "scale": 2.0},
        "weight_g_log1p": {"mean": np.log1p(100.0), "scale": 1.0},
    }
    result = parse_outputs(
        outputs([0.1, 0.8, 0.1], standard=1.0, total=2.0, weight=0.0),
        scalers=scalers,
    )
    assert result.standard_length_cm == pytest.approx(12.0)
    assert result.total_length_cm == pytest.approx(16.0)
    assert result.weight_g == pytest.approx(100.0)
