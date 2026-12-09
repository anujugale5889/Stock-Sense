"""Pydantic schemas for historical consumption and operational baseline forecasting."""

from datetime import date
from typing import Literal

from app.schemas.common import StrictSchema

ForecastStatus = Literal[
    "baseline_ready",
    "insufficient_evidence",
    "stale_or_insufficient_data",
]


class ConsumptionPoint(StrictSchema):
    """Single day of operational consumption history with heuristic eligibility metadata."""

    date: date
    facility_id: str
    medicine_id: str
    units_dispensed: int
    closing_stock: int
    usable_closing_stock: int
    receipts: int
    transfers_in: int
    transfers_out: int
    adjustment_losses: int
    is_eligible_baseline_obs: bool
    exclusion_reason: str | None = None


class ConsumptionSeriesResponse(StrictSchema):
    """Paginated/windowed operational consumption series."""

    facility_id: str | None
    medicine_id: str | None
    start_date: date
    end_date: date
    total: int
    items: list[ConsumptionPoint]


class ForecastPoint(StrictSchema):
    """Single projected day from operational trailing baseline heuristics."""

    date: date
    predicted_units: float
    lower_bound: float | None
    upper_bound: float | None


class ForecastResponse(StrictSchema):
    """Operational baseline forecast with explicit censoring & stale-snapshot disclaimers."""

    medicine_id: str | None
    medicine_name: str
    facility_id: str | None
    facility_name: str
    methodology: Literal["operational_baseline_estimate"] = "operational_baseline_estimate"
    status: ForecastStatus
    accuracy_evaluated: bool = False
    latest_daily_date: date | None
    requested_reference_date: date
    current_calendar_date: date
    data_staleness_days: int
    is_stale_snapshot: bool
    stale_warning: str | None
    history_days: int
    horizon_days: int
    forecast_window_start: date
    forecast_window_end: date
    eligible_observation_days: int
    excluded_observation_days: int
    excluded_stockout_days: int
    excluded_recovery_days: int
    baseline_daily_rate: float | None
    projected_total: float | None
    uncertainty_lower_total: float | None
    uncertainty_upper_total: float | None
    residual_censoring_note: str
    limitations: list[str]
    historical_series: list[ConsumptionPoint]
    forecast_series: list[ForecastPoint]


class BacktestPrediction(StrictSchema):
    """Observed target and competing forecasts for one historical test date."""

    date: date
    actual_units: int
    ml_predicted_units: float
    baseline_predicted_units: float | None


class BacktestMetrics(StrictSchema):
    """Forecast metrics with MAPE restricted to non-zero actual demand."""

    mae: float | None
    rmse: float | None
    mape: float | None
    evaluated_observation_count: int
    mape_observation_count: int
    excluded_zero_demand_cases: int


class ForecastBacktestSeries(StrictSchema):
    """Chronologically separated ML and operational baseline result for one series."""

    facility_id: str
    facility_name: str
    medicine_id: str
    medicine_name: str
    model_name: str
    training_period_start: date
    training_period_end: date
    test_period_start: date
    test_period_end: date
    training_observation_count: int
    test_observation_count: int
    paired_observation_count: int
    ml_metrics: BacktestMetrics
    baseline_metrics: BacktestMetrics
    predictions: list[BacktestPrediction]


class ForecastBacktestResponse(StrictSchema):
    """Backtest results explicitly scoped to simulated historical operational data."""

    label: Literal["HISTORICAL BACKTEST ON SIMULATED DATA"] = (
        "HISTORICAL BACKTEST ON SIMULATED DATA"
    )
    methodology: Literal["ridge_regression_rolling_one_step"] = (
        "ridge_regression_rolling_one_step"
    )
    reference_date: date
    history_start_date: date
    history_end_date: date
    minimum_observations_required: int
    eligible_series_count: int
    skipped_series_count: int
    limitations: list[str]
    series: list[ForecastBacktestSeries]
