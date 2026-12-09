"""Consumption history and operational baseline demand forecast routes."""

from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.schemas.common import ErrorResponse
from app.schemas.forecast import (
    ConsumptionSeriesResponse,
    ForecastBacktestResponse,
    ForecastResponse,
)
from app.services.backtest_service import run_historical_backtest
from app.services.forecast_service import (
    compute_operational_baseline_forecast,
    get_consumption_history,
)

router = APIRouter(tags=["forecasting"])


@router.get(
    "/consumption",
    response_model=ConsumptionSeriesResponse,
    responses={400: {"model": ErrorResponse}, 404: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
def get_consumption(
    facility_id: str | None = Query(default=None, min_length=1, max_length=32),
    medicine_id: str | None = Query(default=None, min_length=1, max_length=32),
    days: int = Query(default=30, ge=7, le=450),
    reference_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
) -> ConsumptionSeriesResponse:
    """Return historical daily consumption series with operational baseline eligibility flags."""
    return get_consumption_history(
        db,
        facility_id=facility_id,
        medicine_id=medicine_id,
        days=days,
        reference_date=reference_date,
    )


@router.get(
    "/forecast",
    response_model=ForecastResponse,
    responses={400: {"model": ErrorResponse}, 404: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
def get_forecast(
    medicine_id: str | None = Query(default=None, min_length=1, max_length=32),
    facility_id: str | None = Query(default=None, min_length=1, max_length=32),
    history_days: int = Query(default=30, ge=7, le=450),
    horizon_days: int = Query(default=7, ge=1, le=90),
    reference_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
) -> ForecastResponse:
    """Compute an explicit operational baseline demand estimate with censoring/staleness disclaimers."""
    return compute_operational_baseline_forecast(
        db,
        medicine_id=medicine_id,
        facility_id=facility_id,
        history_days=history_days,
        horizon_days=horizon_days,
        reference_date=reference_date,
    )


@router.get(
    "/forecast/backtest",
    response_model=ForecastBacktestResponse,
    responses={400: {"model": ErrorResponse}, 404: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
def get_forecast_backtest(
    medicine_id: str | None = Query(default=None, min_length=1, max_length=32),
    facility_id: str | None = Query(default=None, min_length=1, max_length=32),
    history_days: int = Query(default=450, ge=30, le=450),
    reference_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
) -> ForecastBacktestResponse:
    """Compare chronological ML forecasts with the operational baseline on simulated history."""
    return run_historical_backtest(
        db,
        medicine_id=medicine_id,
        facility_id=facility_id,
        history_days=history_days,
        reference_date=reference_date,
    )
