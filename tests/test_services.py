"""Persistence tests using mocked inference; no neural-network download is needed."""
from __future__ import annotations

from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import src.services as services
from src.database import (
    Base,
    Experiment,
    ImageValidationResult,
    ModelVersion,
    PredictionResultRecord,
)
from src.image_validator import ValidationResult
from src.prediction import PredictionResult


@pytest.fixture
def session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    value = sessionmaker(bind=engine)()
    yield value
    value.close()


def _user(session):
    from src.auth import register
    user = register(session, "Test User", "tester", "test@example.com", "long-password", "long-password")
    session.commit()
    return user


def test_rejected_submission_is_saved_without_loading_attribute_model(session, monkeypatch):
    user = _user(session)
    rejected = ValidationResult(False, False, 0.0, "invalid", "bad image", "rejected")
    monkeypatch.setattr(services, "validate_image", Mock(return_value=rejected))
    load_model = Mock(side_effect=AssertionError("must not load"))
    experiment, validation, prediction = services.run_experiment(
        session, user.id, b"bad", validator=object(), load_model_fn=load_model, predict_fn=Mock()
    )
    session.commit()
    assert experiment.status == "REJECTED"
    assert experiment.validation.reason == "bad image"
    assert prediction is None
    load_model.assert_not_called()


def test_successful_submission_persists_prediction_and_model_version(session, monkeypatch):
    user = _user(session)
    accepted = ValidationResult(True, True, 0.8, "tench", "accepted", "accepted")
    result = PredictionResult("juvenile", 0.7, {"fingerling": 0.1, "juvenile": 0.7, "adult": 0.2}, 12.0, 15.0, 200.0)
    monkeypatch.setattr(services, "validate_image", Mock(return_value=accepted))
    experiment, _, prediction = services.run_experiment(
        session, user.id, b"fish", validator=object(), load_model_fn=Mock(return_value=object()), predict_fn=Mock(return_value=result)
    )
    session.commit()
    assert experiment.status == "SUCCESS"
    assert prediction == result
    assert experiment.prediction.growth_stage == "juvenile"
    assert experiment.prediction.model_version.identifier == services.MODEL_IDENTIFIER


def test_analyze_anyway_persists_bypass_and_runs_prediction(session, monkeypatch):
    user = _user(session)
    rejected = ValidationResult(False, False, 0.8, "golden retriever", "not recognized", "rejected")
    result = PredictionResult("juvenile", 0.7, {"fingerling": 0.1, "juvenile": 0.7, "adult": 0.2}, 12.0, 15.0, 200.0)
    monkeypatch.setattr(services, "validate_image", Mock(return_value=rejected))
    experiment, validation, prediction = services.run_experiment(
        session, user.id, b"valid catfish bytes", validator=object(),
        load_model_fn=Mock(return_value=object()), predict_fn=Mock(return_value=result),
        analyze_anyway=True,
    )
    session.commit()
    record = services.user_experiments(session, user.id)[0]
    assert experiment.status == "SUCCESS" and prediction == result
    assert "Verification bypassed" in validation.reason
    assert record.growth_stage == "juvenile" and record.standard_length_cm == 12.0
    assert record.total_length_cm == 15.0 and record.weight_g == 200.0
    assert "Verification bypassed" in record.validation_reason


@pytest.mark.parametrize("label", ["invalid image", "image too small", "insufficient visual detail"])
def test_analyze_anyway_cannot_bypass_unprocessable_image(session, monkeypatch, label):
    user = _user(session)
    failed = ValidationResult(False, False, 0.0, label, "blocked", "rejected")
    load_model = Mock(side_effect=AssertionError("must not load"))
    monkeypatch.setattr(services, "validate_image", Mock(return_value=failed))
    experiment, _, prediction = services.run_experiment(
        session, user.id, b"bad", validator=object(), load_model_fn=load_model,
        predict_fn=Mock(), analyze_anyway=True,
    )
    assert experiment.status == "REJECTED" and prediction is None
    load_model.assert_not_called()


def test_analyze_anyway_can_override_quality_warning(session, monkeypatch):
    user = _user(session)
    warning = ValidationResult(False, False, 0.0, "image quality warning", "too dark", "quality_warning")
    result = PredictionResult("adult", 0.6, {"fingerling": 0.2, "juvenile": 0.2, "adult": 0.6}, 20.0, 25.0, 300.0)
    monkeypatch.setattr(services, "validate_image", Mock(return_value=warning))
    experiment, validation, prediction = services.run_experiment(
        session, user.id, b"readable", validator=object(), load_model_fn=Mock(return_value=object()),
        predict_fn=Mock(return_value=result), analyze_anyway=True,
    )
    session.commit()
    record = services.user_experiments(session, user.id)[0]
    assert experiment.status == "SUCCESS" and prediction == result
    assert "too dark" in validation.reason and "Verification bypassed" in record.validation_reason


def test_user_history_records_remain_readable_after_session_close():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    setup = factory()
    from src.auth import register

    owner = register(
        setup,
        "History Owner",
        "history-owner",
        "owner@example.com",
        "long-password",
        "long-password",
    )
    other = register(
        setup,
        "Other User",
        "other-user",
        "other@example.com",
        "long-password",
        "long-password",
    )
    setup.flush()
    model = ModelVersion(identifier="test-model", description="test")
    accepted = Experiment(user_id=owner.id, status="SUCCESS", processing_ms=15)
    accepted.validation = ImageValidationResult(
        is_valid=True,
        is_fish=True,
        confidence=0.8,
        detected_label="tench",
        reason="accepted",
        status="accepted",
    )
    accepted.prediction = PredictionResultRecord(
        model_version=model,
        growth_stage="adult",
        confidence=0.9,
        probabilities_json='{"fingerling": 0.02, "juvenile": 0.08, "adult": 0.9}',
        standard_length_cm=25.0,
        total_length_cm=30.0,
        weight_g=500.0,
    )
    rejected = Experiment(user_id=owner.id, status="REJECTED", processing_ms=4)
    rejected.validation = ImageValidationResult(
        is_valid=False,
        is_fish=False,
        confidence=0.4,
        detected_label="sports car",
        reason="not a supported fish category",
        status="rejected",
    )
    other_experiment = Experiment(user_id=other.id, status="FAILED")
    setup.add_all([accepted, rejected, other_experiment])
    setup.commit()
    owner_id, other_id, accepted_id = owner.id, other.id, accepted.id
    setup.close()

    read = factory()
    history = services.user_experiments(read, owner_id)
    detail = services.user_experiment(read, owner_id, accepted_id)
    forbidden = services.user_experiment(read, other_id, accepted_id)
    read.close()

    # Every access below happens after Session.close(); ORM relationships would
    # raise DetachedInstanceError here, while the immutable read model remains safe.
    assert {record.status for record in history} == {"SUCCESS", "REJECTED"}
    assert detail.growth_stage == "adult"
    assert detail.model_identifier == "test-model"
    assert detail.probabilities["adult"] == pytest.approx(0.9)
    assert forbidden is None


def test_admin_history_includes_all_users_and_empty_history_is_safe():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    setup = factory()
    from src.auth import register

    first = register(
        setup, "First User", "first-user", "first@example.com",
        "long-password", "long-password"
    )
    second = register(
        setup, "Second User", "second-user", "second@example.com",
        "long-password", "long-password"
    )
    empty = register(
        setup, "Empty User", "empty-user", "empty@example.com",
        "long-password", "long-password"
    )
    setup.flush()
    setup.add_all([
        Experiment(user_id=first.id, status="REJECTED"),
        Experiment(user_id=second.id, status="FAILED"),
    ])
    setup.commit()
    empty_id = empty.id
    setup.close()

    read = factory()
    all_records = services.all_experiments(read)
    empty_records = services.user_experiments(read, empty_id)
    read.close()

    assert {record.username for record in all_records} == {"first-user", "second-user"}
    assert empty_records == []
