"""Read-only dashboard overview and snapshot status endpoints."""

from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.schemas.common import ErrorResponse
from app.schemas.dashboard import DashboardOverviewResponse, SnapshotStatusResponse
from app.services.overview_service import get_dashboard_overview, get_snapshot_status
from app.services.stock_metrics import resolve_reference_date

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get(
    "/overview",
    response_model=DashboardOverviewResponse,
    responses={400: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
def read_dashboard_overview(
    reference_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
) -> DashboardOverviewResponse:
    """Return operational network overview KPIs, risk counts, category coverage, and alerts."""
    ref_date = resolve_reference_date(reference_date)
    return get_dashboard_overview(db, reference_date=ref_date)


@router.get(
    "/snapshot-status",
    response_model=SnapshotStatusResponse,
    responses={500: {"model": ErrorResponse}},
)
def read_snapshot_status(db: Session = Depends(get_db)) -> SnapshotStatusResponse:
    """Return read-only database population status and available daily history range."""
    return get_snapshot_status(db)
