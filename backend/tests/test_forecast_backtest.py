"""Focused tests for chronological simulated-data forecasting backtests."""

from datetime import date, timedelta
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from sqlalchemy.orm import sessionmaker

from app.schemas.forecast import ForecastBacktestResponse
from app.services.backtest_service import _chronological_split, _metrics, _paired_metrics
from tests.conftest import asgi_get


def test_chronological_split_keeps_all_test_observations_in_the_future() -> None:
    start = date(2026, 1, 1)
    points = [(start + timedelta(days=index), index % 8) for index in range(40)]

    training, test = _chronological_split(points)

    assert len(training) == 32
    assert training[-1][0] < test[0][0]
    assert training + test == points


def test_metrics_include_zero_targets_except_for_mape() -> None:
    metrics = _metrics([0, 2, 4], [1.0, 1.0, 6.0])

    assert metrics.mae == 1.3333
    assert metrics.rmse == 1.4142
    assert metrics.mape == 50.0
    assert metrics.mape_observation_count == 2
    assert metrics.excluded_zero_demand_cases == 1

    zero_only = _metrics([0, 0], [1.0, 2.0])
    assert zero_only.mape is None
    assert zero_only.mape_observation_count == 0
    assert zero_only.excluded_zero_demand_cases == 2


def test_model_metrics_use_only_identical_dates_with_baseline_predictions() -> None:
    ml_metrics, baseline_metrics, paired_count = _paired_metrics(
        [0, 2, 4],
        [10.0, 1.0, 6.0],
        [None, 1.0, 3.0],
    )

    assert paired_count == 2
    assert ml_metrics.evaluated_observation_count == 2
    assert baseline_metrics.evaluated_observation_count == 2
    assert ml_metrics.mae == 1.5
    assert baseline_metrics.mae == 1.0
    assert ml_metrics.excluded_zero_demand_cases == 0


def test_backtest_api_is_labeled_chronological_and_reproducible(
    seeded_api_env: tuple[FastAPI, str, Path, sessionmaker[Any]],
) -> None:
    app, _db_url, _db_path, _factory = seeded_api_env
    params = {"history_days": 45}

    status_first, _, body_first = asgi_get(app, "/api/forecast/backtest", params)
    status_second, _, body_second = asgi_get(app, "/api/forecast/backtest", params)

    assert status_first == status_second == 200
    assert body_first == body_second
    response = ForecastBacktestResponse.model_validate(body_first)
    assert response.label == "HISTORICAL BACKTEST ON SIMULATED DATA"
    assert response.eligible_series_count > 1
    assert any("simulated" in item.lower() for item in response.limitations)
    assert any("not real-world" in item.lower() for item in response.limitations)
    for series in response.series:
        assert series.model_name.startswith("NumPy Ridge Regression")
        assert series.training_period_end < series.test_period_start
        assert series.test_observation_count == len(series.predictions)
        assert series.paired_observation_count == series.ml_metrics.evaluated_observation_count
        assert series.paired_observation_count == series.baseline_metrics.evaluated_observation_count
        assert series.ml_metrics.mae is None or series.ml_metrics.mae >= 0
        assert series.baseline_metrics.rmse is None or series.baseline_metrics.rmse >= 0
        assert series.baseline_metrics.evaluated_observation_count == sum(
            prediction.baseline_predicted_units is not None
            for prediction in series.predictions
        )
        assert sum(
            prediction.actual_units == 0 for prediction in series.predictions
        ) == series.ml_metrics.excluded_zero_demand_cases
