from __future__ import annotations

import pytest

import src.ui as ui
from src.image_validator import ValidationResult
from src.prediction import PredictionResult


class StreamlitRecorder:
    def __init__(self):
        self.markdown_calls = []
        self.warnings = []
        self.errors = []
        self.images = []

    def markdown(self, body, **kwargs):
        self.markdown_calls.append(str(body))

    def warning(self, body, **kwargs):
        self.warnings.append(str(body))

    def error(self, body, **kwargs):
        self.errors.append(str(body))

    def image(self, image, **kwargs):
        self.images.append((image, kwargs))


@pytest.mark.parametrize("stage", ["fingerling", "juvenile", "adult"])
def test_results_show_stage_and_biometrics_without_internal_diagnostics(monkeypatch, stage):
    recorder = StreamlitRecorder()
    monkeypatch.setattr(ui, "st", recorder)
    result = PredictionResult(
        stage,
        0.61,
        {"fingerling": 0.1, "juvenile": 0.61, "adult": 0.29},
        12.5,
        15.2,
        210.0,
    )

    ui.render_results(result)

    rendered = " ".join(recorder.markdown_calls)
    assert f"Predicted growth stage: <strong>{stage.title()}</strong>" in rendered
    assert "Standard length" in rendered
    assert "Total length" in rendered
    assert "Estimated weight" in rendered
    assert "confidence" not in rendered.lower()
    assert "probabilit" not in rendered.lower()


def test_accepted_validation_hides_generic_score(monkeypatch):
    recorder = StreamlitRecorder()
    monkeypatch.setattr(ui, "st", recorder)

    ui.render_validation_details(
        ValidationResult(True, True, 0.187, "tench", "internal reason", "accepted")
    )

    rendered = " ".join(recorder.markdown_calls)
    assert "Image accepted for analysis" in rendered
    assert "18.7" not in rendered
    assert "ImageNet" not in rendered


def test_implausible_total_length_produces_warning(monkeypatch):
    recorder = StreamlitRecorder()
    monkeypatch.setattr(ui, "st", recorder)
    result = PredictionResult("adult", 0.9, {"adult": 0.9}, 30.0, 25.0, 500.0)

    ui.render_results(result)

    assert any("smaller than the standard length" in warning for warning in recorder.warnings)


def test_corrupted_preview_shows_error_and_no_image(monkeypatch):
    recorder = StreamlitRecorder()
    monkeypatch.setattr(ui, "st", recorder)

    assert ui.render_preview(b"not an image", "bad.png") is False
    assert recorder.errors
    assert recorder.images == []
