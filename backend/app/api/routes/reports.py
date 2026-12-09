"""Activity log, operational report summaries, CSV exports, and safe settings metadata routes."""

from datetime import date

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.schemas.common import ErrorResponse
from app.schemas.reports import (
    ActivityLogListResponse,
    ReportKind,
    ReportSummaryResponse,
    SettingsInfoResponse,
)
from app.services.report_service import (
    build_report_summary,
    export_report_csv,
    get_safe_settings_info,
    list_activity_logs,
)
from app.services.stock_metrics import resolve_reference_date

router = APIRouter(tags=["reports_and_settings"])


@router.get(
    "/activity",
    response_model=ActivityLogListResponse,
    responses={400: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
def get_activity_log(
    event_type: str | None = Query(default=None, min_length=1, max_length=40),
    facility_id: str | None = Query(default=None, min_length=1, max_length=32),
    medicine_id: str | None = Query(default=None, min_length=1, max_length=32),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> ActivityLogListResponse:
    """List operational audit trail entries."""
    return list_activity_logs(
        db,
        event_type=event_type,
        facility_id=facility_id,
        medicine_id=medicine_id,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/reports/summary",
    response_model=ReportSummaryResponse,
    responses={400: {"model": ErrorResponse}, 422: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
def get_report_summary(
    kind: ReportKind = Query(...),
    reference_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
) -> ReportSummaryResponse:
    """Generate an operational report summary table from live database records."""
    ref_date = resolve_reference_date(reference_date)
    return build_report_summary(db, kind=kind, reference_date=ref_date)


@router.get(
    "/reports/export",
    responses={
        200: {"content": {"text/csv": {}}},
        400: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
)
def get_report_export(
    kind: ReportKind = Query(...),
    reference_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
) -> Response:
    """Export an operational report as UTF-8 CSV with spreadsheet formula-injection neutralization."""
    ref_date = resolve_reference_date(reference_date)
    filename, csv_content = export_report_csv(db, kind=kind, reference_date=ref_date)
    return Response(
        content=csv_content,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get(
    "/settings/info",
    response_model=SettingsInfoResponse,
    responses={500: {"model": ErrorResponse}},
)
def get_settings_info(db: Session = Depends(get_db)) -> SettingsInfoResponse:
    """Return safe, non-secret application and policy reference metadata."""
    return get_safe_settings_info(db)
