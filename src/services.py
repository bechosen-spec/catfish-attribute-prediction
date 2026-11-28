"""Experiment persistence and detached-safe read models for the application."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import json
import time
import uuid

from sqlalchemy import func, select

from src.analysis import predict_if_valid
from src.config import PRIVATE_IMAGE_DIR
from src.database import (
    Experiment,
    ImageValidationResult,
    ModelVersion,
    PredictionResultRecord,
    User,
    utcnow,
)
from src.image_validator import validate_image
from src.model import ModelLoadError


MODEL_IDENTIFIER = "efficientnetb0-multitask-v1"


@dataclass(frozen=True)
class ExperimentRecord:
    """All history fields needed by the UI, safe to use after session close."""

    id: int
    user_id: int
    username: str
    submitted_at: datetime
    status: str
    processing_ms: int | None
    validation_status: str | None
    validation_reason: str | None
    growth_stage: str | None
    prediction_confidence: float | None
    probabilities_json: str | None
    standard_length_cm: float | None
    total_length_cm: float | None
    weight_g: float | None
    model_identifier: str | None

    @property
    def probabilities(self) -> dict[str, float] | None:
        """Return persisted growth-stage probabilities when prediction succeeded."""
        if self.probabilities_json is None:
            return None
        return json.loads(self.probabilities_json)


def _model_version(session):
    item = session.scalar(
        select(ModelVersion).where(ModelVersion.identifier == MODEL_IDENTIFIER)
    )
    if not item:
        item = ModelVersion(
            identifier=MODEL_IDENTIFIER,
            description=(
                "EfficientNetB0 shared-backbone model for developmental-stage "
                "classification and biometric estimation."
            ),
        )
        session.add(item)
        session.flush()
    return item


def run_experiment(
    session,
    user_id,
    data,
    *,
    validator,
    load_model_fn,
    predict_fn,
    retain_image=False,
    analyze_anyway=False,
):
    started = time.perf_counter()
    exp = Experiment(user_id=user_id)
    session.add(exp)
    session.flush()
    validation = validate_image(data, validator)
    can_bypass = validation.fish_verification_bypassable
    if analyze_anyway and not validation.is_valid and can_bypass:
        validation = type(validation)(
            validation.is_valid, validation.is_fish, validation.confidence,
            validation.detected_label,
            f"Verification bypassed by user. Original verification result: {validation.reason}",
            validation.status,
        )
    exp.validation = ImageValidationResult(
        is_valid=validation.is_valid,
        is_fish=validation.is_fish,
        confidence=validation.confidence,
        detected_label=validation.detected_label,
        reason=validation.reason,
        status=validation.status,
    )
    if not validation.is_valid and (not analyze_anyway or not can_bypass):
        exp.status = "REJECTED"
        exp.processing_ms = round((time.perf_counter() - started) * 1000)
        session.flush()
        return exp, validation, None
    try:
        prediction = (
            predict_fn(data, load_model_fn())
            if analyze_anyway and not validation.is_valid and can_bypass
            else predict_if_valid(
                data,
                validation,
                load_model_fn=load_model_fn,
                predict_fn=predict_fn,
            )
        )
        exp.prediction = PredictionResultRecord(
            experiment_id=exp.id,
            model_version_id=_model_version(session).id,
            growth_stage=prediction.growth_stage,
            confidence=prediction.confidence,
            probabilities_json=json.dumps(prediction.probabilities),
            standard_length_cm=prediction.standard_length_cm,
            total_length_cm=prediction.total_length_cm,
            weight_g=prediction.weight_g,
        )
        exp.status = "SUCCESS"
        if retain_image:
            PRIVATE_IMAGE_DIR.mkdir(parents=True, exist_ok=True)
            target = PRIVATE_IMAGE_DIR / f"{uuid.uuid4().hex}.bin"
            target.write_bytes(data)
            exp.image_path = str(target)
        exp.processing_ms = round((time.perf_counter() - started) * 1000)
        session.flush()
        return exp, validation, prediction
    except ModelLoadError:
        # Deployment configuration errors must be explicit and must not be
        # recorded as if a normal inference attempt failed.
        raise
    except Exception:
        # Keep the failed experiment and validation result; never invent outputs.
        exp.status = "FAILED"
        exp.processing_ms = round((time.perf_counter() - started) * 1000)
        session.flush()
        return exp, validation, None


def _experiment_query():
    """Select plain columns so callers never depend on lazy ORM relationships."""
    return (
        select(
            Experiment.id.label("id"),
            Experiment.user_id.label("user_id"),
            User.username.label("username"),
            Experiment.submitted_at.label("submitted_at"),
            Experiment.status.label("status"),
            Experiment.processing_ms.label("processing_ms"),
            ImageValidationResult.status.label("validation_status"),
            ImageValidationResult.reason.label("validation_reason"),
            PredictionResultRecord.growth_stage.label("growth_stage"),
            PredictionResultRecord.confidence.label("prediction_confidence"),
            PredictionResultRecord.probabilities_json.label("probabilities_json"),
            PredictionResultRecord.standard_length_cm.label("standard_length_cm"),
            PredictionResultRecord.total_length_cm.label("total_length_cm"),
            PredictionResultRecord.weight_g.label("weight_g"),
            ModelVersion.identifier.label("model_identifier"),
        )
        .join(User, User.id == Experiment.user_id)
        .outerjoin(
            ImageValidationResult,
            ImageValidationResult.experiment_id == Experiment.id,
        )
        .outerjoin(
            PredictionResultRecord,
            PredictionResultRecord.experiment_id == Experiment.id,
        )
        .outerjoin(
            ModelVersion,
            ModelVersion.id == PredictionResultRecord.model_version_id,
        )
    )


def _records(session, statement) -> list[ExperimentRecord]:
    return [ExperimentRecord(**row) for row in session.execute(statement).mappings()]


def user_experiments(session, user_id: int) -> list[ExperimentRecord]:
    """Return one user's history as immutable values, newest first."""
    statement = (
        _experiment_query()
        .where(Experiment.user_id == user_id)
        .order_by(Experiment.submitted_at.desc())
    )
    return _records(session, statement)


def user_experiment(session, user_id: int, experiment_id: int) -> ExperimentRecord | None:
    """Return detail only when the requested experiment belongs to the user."""
    statement = _experiment_query().where(
        Experiment.user_id == user_id,
        Experiment.id == experiment_id,
    )
    records = _records(session, statement)
    return records[0] if records else None


def all_experiments(session, *, successful_only: bool = False) -> list[ExperimentRecord]:
    """Return administrator-visible records without attached ORM state."""
    statement = _experiment_query()
    if successful_only:
        statement = statement.where(Experiment.status == "SUCCESS")
    return _records(session, statement.order_by(Experiment.submitted_at.desc()))


def admin_stats(session):
    today = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    active_since = today - timedelta(days=30)
    return {
        "users": session.scalar(select(func.count(User.id))),
        "experiments": session.scalar(select(func.count(Experiment.id))),
        "successful": session.scalar(
            select(func.count(Experiment.id)).where(Experiment.status == "SUCCESS")
        ),
        "unsuccessful": session.scalar(
            select(func.count(Experiment.id)).where(Experiment.status != "SUCCESS")
        ),
        "today": session.scalar(
            select(func.count(Experiment.id)).where(Experiment.submitted_at >= today)
        ),
        "active": session.scalar(
            select(func.count(User.id)).where(User.last_login_at >= active_since)
        ),
    }
