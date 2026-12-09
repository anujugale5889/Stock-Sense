"""Read-only, chronological ML backtests over eligible operational consumption."""

from __future__ import annotations

from datetime import date, timedelta
import math

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.models import DailyConsumption, Facility, Medicine, StockoutEvent
from app.schemas.forecast import (
    BacktestMetrics,
    BacktestPrediction,
    ForecastBacktestResponse,
    ForecastBacktestSeries,
)
from app.services.stock_metrics import ApiDomainError, assess_baseline_eligibility

MODEL_NAME = "NumPy Ridge Regression (lag-1/2/7, rolling mean-7, weekday seasonality)"
MINIMUM_ELIGIBLE_OBSERVATIONS = 30
LAG_OBSERVATIONS = 7
TRAIN_FRACTION = 0.8
RIDGE_ALPHA = 1.0
BACKTEST_LIMITATIONS = [
    "HISTORICAL BACKTEST ON SIMULATED DATA; this is not real-world clinical or hospital validation.",
    "Operational dispensing is only a proxy for demand. Eligibility uses conservative stockout heuristics and cannot prove that all demand was uncensored.",
    "The ML model is fit only on the chronological training segment. Test forecasts use prior observed eligible consumption in a rolling one-step evaluation.",
    "MAPE excludes zero-demand targets because percentage error is undefined for zero actual demand; MAE and RMSE include them.",
]


def _features(history: list[tuple[date, int]], target_date: date) -> np.ndarray:
    """Build deterministic lag, trailing-mean, and weekday features from prior points only."""
    values = [value for _, value in history]
    weekday_angle = 2.0 * math.pi * target_date.weekday() / 7.0
    return np.asarray(
        [
            float(values[-1]),
            float(values[-2]),
            float(values[-7]),
            float(sum(values[-7:]) / 7.0),
            math.sin(weekday_angle),
            math.cos(weekday_angle),
        ],
        dtype=np.float64,
    )


def _fit_ridge(training: list[tuple[date, int]]) -> tuple[float, np.ndarray]:
    """Fit ridge regression on supervised examples contained entirely in training data."""
    design_rows: list[np.ndarray] = []
    targets: list[float] = []
    for target_idx in range(LAG_OBSERVATIONS, len(training)):
        design_rows.append(_features(training[:target_idx], training[target_idx][0]))
        targets.append(float(training[target_idx][1]))

    x = np.vstack(design_rows)
    y = np.asarray(targets, dtype=np.float64)
    x_mean = x.mean(axis=0)
    y_mean = float(y.mean())
    centered_x = x - x_mean
    coefficients = np.linalg.solve(
        centered_x.T @ centered_x + RIDGE_ALPHA * np.eye(centered_x.shape[1]),
        centered_x.T @ (y - y_mean),
    )
    intercept = y_mean - float(x_mean @ coefficients)
    return intercept, coefficients


def _chronological_split(
    points: list[tuple[date, int]],
) -> tuple[list[tuple[date, int]], list[tuple[date, int]]]:
    """Split observations in date order without shuffling."""
    split_idx = int(len(points) * TRAIN_FRACTION)
    if split_idx <= LAG_OBSERVATIONS + 1 or split_idx >= len(points):
        return [], []
    return points[:split_idx], points[split_idx:]


def _metrics(actual: list[int], predicted: list[float]) -> BacktestMetrics:
    """Calculate MAE/RMSE for all targets and MAPE only for non-zero actuals."""
    if not actual:
        return BacktestMetrics(
            mae=None,
            rmse=None,
            mape=None,
            evaluated_observation_count=0,
            mape_observation_count=0,
            excluded_zero_demand_cases=0,
        )
    errors = np.asarray(predicted, dtype=np.float64) - np.asarray(actual, dtype=np.float64)
    nonzero = np.asarray(actual, dtype=np.float64) != 0
    mape = (
        float(np.mean(np.abs(errors[nonzero] / np.asarray(actual, dtype=np.float64)[nonzero])) * 100)
        if bool(nonzero.any())
        else None
    )
    return BacktestMetrics(
        mae=round(float(np.mean(np.abs(errors))), 4),
        rmse=round(float(np.sqrt(np.mean(np.square(errors)))), 4),
        mape=round(mape, 4) if mape is not None else None,
        evaluated_observation_count=len(actual),
        mape_observation_count=int(nonzero.sum()),
        excluded_zero_demand_cases=int((~nonzero).sum()),
    )


def _paired_metrics(
    actual: list[int],
    ml_predicted: list[float],
    baseline_predicted: list[float | None],
) -> tuple[BacktestMetrics, BacktestMetrics, int]:
    """Compare both models only on dates with an actual and baseline forecast."""
    if len(actual) != len(ml_predicted) or len(actual) != len(baseline_predicted):
        raise ValueError("Backtest prediction arrays must have matching lengths.")
    paired = [
        index for index, prediction in enumerate(baseline_predicted)
        if prediction is not None
    ]
    paired_actual = [actual[index] for index in paired]
    paired_ml = [ml_predicted[index] for index in paired]
    paired_baseline = [baseline_predicted[index] for index in paired]
    return (
        _metrics(paired_actual, paired_ml),
        _metrics(paired_actual, [value for value in paired_baseline if value is not None]),
        len(paired),
    )


def run_historical_backtest(
    db: Session,
    *,
    facility_id: str | None = None,
    medicine_id: str | None = None,
    history_days: int = 450,
    reference_date: date | None = None,
) -> ForecastBacktestResponse:
    """Evaluate ridge regression against an operational trailing-mean baseline."""
    latest_daily_date = db.scalar(select(func.max(DailyConsumption.date)))
    effective_reference = reference_date or latest_daily_date or settings.snapshot_date
    history_start = effective_reference - timedelta(days=history_days - 1)

    facilities = {item.id: item for item in db.scalars(select(Facility)).all()}
    medicines = {item.id: item for item in db.scalars(select(Medicine)).all()}
    if facility_id is not None and facility_id not in facilities:
        raise ApiDomainError(
            status_code=404,
            code="facility_not_found",
            message=f"Unknown facility_id: {facility_id}",
        )
    if medicine_id is not None and medicine_id not in medicines:
        raise ApiDomainError(
            status_code=404,
            code="medicine_not_found",
            message=f"Unknown medicine_id: {medicine_id}",
        )

    stmt = (
        select(DailyConsumption)
        .where(
            DailyConsumption.date >= history_start - timedelta(days=1),
            DailyConsumption.date <= effective_reference,
        )
        .order_by(DailyConsumption.facility_id, DailyConsumption.medicine_id, DailyConsumption.date)
    )
    if facility_id is not None:
        stmt = stmt.where(DailyConsumption.facility_id == facility_id)
    if medicine_id is not None:
        stmt = stmt.where(DailyConsumption.medicine_id == medicine_id)
    rows = list(db.scalars(stmt).all())

    stockouts_by_key: dict[tuple[str, str], list[tuple[date, date | None]]] = {}
    for event in db.scalars(
        select(StockoutEvent).where(StockoutEvent.start_date <= effective_reference)
    ).all():
        stockouts_by_key.setdefault((event.facility_id, event.medicine_id), []).append(
            (event.start_date, event.end_date)
        )
    assessed = assess_baseline_eligibility(
        rows=rows,
        facility_types={key: item.facility_type for key, item in facilities.items()},
        stockouts_by_key=stockouts_by_key,
        window_start=history_start,
        reference_date=effective_reference,
    )

    observations: dict[tuple[str, str], list[tuple[date, int]]] = {}
    for row, is_eligible, _reason in assessed:
        if is_eligible and row.date >= history_start:
            observations.setdefault((row.facility_id, row.medicine_id), []).append(
                (row.date, int(row.units_dispensed))
            )

    results: list[ForecastBacktestSeries] = []
    skipped_count = 0
    for (series_facility_id, series_medicine_id), points in sorted(observations.items()):
        if len(points) < MINIMUM_ELIGIBLE_OBSERVATIONS:
            skipped_count += 1
            continue
        training, test = _chronological_split(points)
        if not training:
            skipped_count += 1
            continue

        intercept, coefficients = _fit_ridge(training)
        test_actuals: list[int] = []
        ml_predictions: list[float] = []
        baseline_predictions: list[float | None] = []
        prediction_rows: list[BacktestPrediction] = []
        for test_offset, (target_date, actual) in enumerate(test):
            prior_observations = points[: len(training) + test_offset]
            ml_prediction = max(
                0.0,
                float(intercept + _features(prior_observations, target_date) @ coefficients),
            )
            baseline_window = [
                value
                for observed_date, value in prior_observations
                if target_date - timedelta(days=28) <= observed_date < target_date
            ]
            baseline_prediction = (
                max(0.0, sum(baseline_window) / len(baseline_window))
                if baseline_window
                else None
            )
            test_actuals.append(actual)
            ml_predictions.append(ml_prediction)
            baseline_predictions.append(baseline_prediction)
            prediction_rows.append(
                BacktestPrediction(
                    date=target_date,
                    actual_units=actual,
                    ml_predicted_units=round(ml_prediction, 4),
                    baseline_predicted_units=(
                        round(baseline_prediction, 4)
                        if baseline_prediction is not None
                        else None
                    ),
                )
            )

        facility = facilities[series_facility_id]
        medicine = medicines[series_medicine_id]
        ml_metrics, baseline_metrics, paired_count = _paired_metrics(
            test_actuals, ml_predictions, baseline_predictions
        )
        results.append(
            ForecastBacktestSeries(
                facility_id=series_facility_id,
                facility_name=facility.name,
                medicine_id=series_medicine_id,
                medicine_name=medicine.name,
                model_name=MODEL_NAME,
                training_period_start=training[0][0],
                training_period_end=training[-1][0],
                test_period_start=test[0][0],
                test_period_end=test[-1][0],
                training_observation_count=len(training),
                test_observation_count=len(test),
                paired_observation_count=paired_count,
                ml_metrics=ml_metrics,
                baseline_metrics=baseline_metrics,
                predictions=prediction_rows,
            )
        )

    return ForecastBacktestResponse(
        reference_date=effective_reference,
        history_start_date=history_start,
        history_end_date=effective_reference,
        minimum_observations_required=MINIMUM_ELIGIBLE_OBSERVATIONS,
        eligible_series_count=len(results),
        skipped_series_count=skipped_count,
        limitations=BACKTEST_LIMITATIONS,
        series=results,
    )
