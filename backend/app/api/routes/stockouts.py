"""Operational stockout risk watchlist and episode history routes."""

from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.schemas.common import ErrorResponse, RiskTier
from app.schemas.stockouts import StockoutIntelligenceResponse
from app.services.stock_metrics import resolve_reference_date
from app.services.stockout_service import get_stockout_intelligence

router = APIRouter(tags=["stockouts"])


@router.get(
    "/stockouts",
    response_model=StockoutIntelligenceResponse,
    responses={400: {"model": ErrorResponse}, 404: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
def get_stockouts(
    facility_id: str | None = Query(default=None, min_length=1, max_length=32),
    medicine_id: str | None = Query(default=None, min_length=1, max_length=32),
    cause: str | None = Query(default=None, min_length=1, max_length=40),
    risk_tier: RiskTier | None = Query(default=None),
    open_only: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    reference_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
) -> StockoutIntelligenceResponse:
    """Return operational facility x medicine risk watchlist and recorded stockout events."""
    ref_date = resolve_reference_date(reference_date)
    return get_stockout_intelligence(
        db,
        reference_date=ref_date,
        facility_id=facility_id,
        medicine_id=medicine_id,
        cause=cause,
        risk_tier=risk_tier,
        open_only=open_only,
        limit=limit,
        offset=offset,
    )
