"""Pydantic schemas for stockout intelligence watchlist and event history."""

from datetime import date, datetime

from app.schemas.common import RiskTier, StrictSchema


class StockoutEventItem(StrictSchema):
    """Operational stockout episode row (no hidden simulator fields)."""

    id: int
    facility_id: str
    facility_code: str
    facility_name: str
    medicine_id: str
    medicine_name: str
    start_date: date
    end_date: date | None
    stockout_days: int
    estimated_unmet_units: int | None
    cause: str
    notes: str | None
    is_open: bool
    created_at: datetime


class StockoutWatchlistItem(StrictSchema):
    """Facility x medicine operational stockout risk row."""

    facility_id: str
    facility_code: str
    facility_name: str
    medicine_id: str
    medicine_name: str
    category: str
    usable_stock: int
    pending_in_units: int
    trailing_daily_use: float | None
    eligible_observation_days: int
    days_of_stock: float | None
    depletion_estimate_date: date | None
    safety_buffer_days: int
    risk_tier: RiskTier | None
    has_open_stockout: bool
    explanation: str
    recommended_action: str


class StockoutIntelligenceResponse(StrictSchema):
    """Combined stockout watchlist and historical/open episode register."""

    reference_date: date
    watchlist_total: int
    watchlist: list[StockoutWatchlistItem]
    events_total: int
    limit: int
    offset: int
    events: list[StockoutEventItem]
