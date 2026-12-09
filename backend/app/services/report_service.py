"""Operational reports, formula-safe CSV export, activity feed, and safe settings metadata."""

from __future__ import annotations

import csv
from datetime import date
import io
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.models import ActivityLog, DailyConsumption
from app.schemas.reports import (
    ActivityLogListResponse,
    ActivityLogOut,
    ReportKind,
    ReportSummaryResponse,
    SettingsInfoResponse,
)
from app.services.expiry_service import get_expiry_intelligence
from app.services.forecast_service import compute_operational_baseline_forecast
from app.services.procurement_service import (
    TRANSFER_EXPIRY_SAFETY_MARGIN_DAYS,
    list_drafts,
)
from app.services.redistribution_service import get_redistribution_recommendations, list_transfers
from app.services.stock_metrics import build_medicine_summaries
from app.services.stockout_service import get_stockout_intelligence


def _sanitize_csv_cell(value: Any) -> str:
    """Neutralize spreadsheet formula-injection prefixes (=, +, -, @, tab, CR) while preserving values."""
    if value is None:
        return ""
    text = str(value)
    if text and (
        text.startswith(("\t", "\r"))
        or text.lstrip().startswith(("=", "+", "-", "@"))
    ):
        return f"'{text}"
    return text


def list_activity_logs(
    db: Session,
    *,
    event_type: str | None = None,
    facility_id: str | None = None,
    medicine_id: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> ActivityLogListResponse:
    """Return paginated operational activity logs newest-first."""
    stmt = select(ActivityLog).order_by(
        ActivityLog.created_at.desc(),
        ActivityLog.id.desc(),
    )
    if event_type is not None:
        stmt = stmt.where(ActivityLog.event_type == event_type)
    if facility_id is not None:
        stmt = stmt.where(ActivityLog.facility_id == facility_id)
    if medicine_id is not None:
        stmt = stmt.where(ActivityLog.medicine_id == medicine_id)

    total = db.scalar(
        select(func.count()).select_from(stmt.order_by(None).subquery())
    ) or 0
    sliced = db.scalars(stmt.limit(limit).offset(offset)).all()
    return ActivityLogListResponse(
        total=total,
        limit=limit,
        offset=offset,
        items=[
            ActivityLogOut(
                id=a.id,
                event_type=a.event_type,
                title=a.title,
                detail=a.detail,
                facility_id=a.facility_id,
                medicine_id=a.medicine_id,
                created_at=a.created_at,
            )
            for a in sliced
        ],
    )


def build_report_summary(
    db: Session,
    *,
    kind: ReportKind,
    reference_date: date,
) -> ReportSummaryResponse:
    """Build operational report rows strictly from live operational database records."""
    if kind == "inventory_snapshot":
        meds = build_medicine_summaries(db, reference_date=reference_date)
        return ReportSummaryResponse(
            kind=kind,
            title="Inventory Snapshot Report",
            reference_date=reference_date,
            columns=[
                "Medicine ID",
                "Medicine",
                "Category",
                "Physical Units",
                "Usable Units",
                "Reserved Units",
                "Daily Use",
                "Coverage Days",
                "Risk Tier",
                "Earliest Batch",
                "Earliest Expiry",
            ],
            rows=[
                [
                    m.id,
                    m.name,
                    m.category,
                    m.physical_stock,
                    m.usable_stock,
                    m.reserved_stock,
                    m.trailing_daily_use,
                    m.coverage_days,
                    m.risk_tier,
                    m.earliest_expiry_batch,
                    m.earliest_expiry_date.isoformat() if m.earliest_expiry_date else None,
                ]
                for m in meds
            ],
            row_count=len(meds),
        )

    if kind == "demand_summary":
        forecast = compute_operational_baseline_forecast(
            db,
            history_days=30,
            horizon_days=7,
            reference_date=reference_date,
        )
        return ReportSummaryResponse(
            kind=kind,
            title="Operational Demand & Baseline Summary",
            reference_date=reference_date,
            columns=[
                "Date",
                "Units Dispensed",
                "Closing Stock",
                "Usable Closing Stock",
                "Eligible Baseline Obs",
                "Exclusion Reason",
            ],
            rows=[
                [
                    pt.date.isoformat(),
                    pt.units_dispensed,
                    pt.closing_stock,
                    pt.usable_closing_stock,
                    pt.is_eligible_baseline_obs,
                    pt.exclusion_reason,
                ]
                for pt in forecast.historical_series
            ],
            row_count=len(forecast.historical_series),
        )

    if kind == "stockout_summary":
        st = get_stockout_intelligence(db, reference_date=reference_date, limit=200, offset=0)
        return ReportSummaryResponse(
            kind=kind,
            title="Stockout Watchlist & Episode Summary",
            reference_date=reference_date,
            columns=[
                "Facility",
                "Medicine",
                "Usable Stock",
                "Pending In",
                "Daily Use",
                "Days of Stock",
                "Risk Tier",
                "Open Stockout",
                "Explanation",
            ],
            rows=[
                [
                    w.facility_name,
                    w.medicine_name,
                    w.usable_stock,
                    w.pending_in_units,
                    w.trailing_daily_use,
                    w.days_of_stock,
                    w.risk_tier,
                    w.has_open_stockout,
                    w.explanation,
                ]
                for w in st.watchlist
            ],
            row_count=len(st.watchlist),
        )

    if kind == "expiry_summary":
        exp = get_expiry_intelligence(db, reference_date=reference_date, window_days=90, limit=500, offset=0)
        return ReportSummaryResponse(
            kind=kind,
            title="Batch Expiry Intelligence Report",
            reference_date=reference_date,
            columns=[
                "Facility",
                "Medicine",
                "Batch Number",
                "Cohort",
                "Status",
                "On Hand",
                "Expiry Date",
                "Days Left",
                "Reviewed At",
            ],
            rows=[
                [
                    b.facility_name,
                    b.medicine_name,
                    b.batch_number,
                    b.cohort,
                    b.status,
                    b.quantity_on_hand,
                    b.expiry_date.isoformat() if b.expiry_date else None,
                    b.days_until_expiry,
                    b.reviewed_at.isoformat() if b.reviewed_at else None,
                ]
                for b in exp.items
            ],
            row_count=len(exp.items),
        )

    if kind == "procurement_draft":
        drafts = list_drafts(db)
        return ReportSummaryResponse(
            kind=kind,
            title="Procurement Draft Queue Report",
            reference_date=reference_date,
            columns=[
                "Draft ID",
                "Facility",
                "Medicine",
                "Action Type",
                "Source Facility",
                "Recommended Units",
                "Draft Units",
                "Status",
                "Updated At",
            ],
            rows=[
                [
                    d.id,
                    d.facility_name,
                    d.medicine_name,
                    d.action_type,
                    d.source_facility_id,
                    d.recommended_units,
                    d.draft_units,
                    d.status,
                    d.updated_at.isoformat(),
                ]
                for d in drafts.items
            ],
            row_count=len(drafts.items),
        )

    if kind == "redistribution_summary":
        recs = get_redistribution_recommendations(db, reference_date=reference_date)
        transfers = list_transfers(db, limit=100, offset=0)
        rows = [
            [
                "Recommendation",
                r.source_facility_id,
                r.target_facility_id,
                r.medicine_name,
                r.recommended_units,
                r.eligible_batch_number,
                r.explanation,
            ]
            for r in recs.items
        ] + [
            [
                f"Transfer ({t.status})",
                t.source_facility_id,
                t.target_facility_id,
                t.medicine_name,
                t.quantity,
                t.request_group_id,
                t.authorised_by or "Pending",
            ]
            for t in transfers.items
        ]
        return ReportSummaryResponse(
            kind=kind,
            title="Redistribution Recommendations & Transfers Report",
            reference_date=reference_date,
            columns=[
                "Entry Type",
                "Source Facility",
                "Target Facility",
                "Medicine",
                "Units",
                "Lot / Request Group",
                "Notes / Authorised By",
            ],
            rows=rows,
            row_count=len(rows),
        )

    # activity_log
    logs = list_activity_logs(db, limit=200, offset=0)
    return ReportSummaryResponse(
        kind=kind,
        title="Operational Activity Log Report",
        reference_date=reference_date,
        columns=["ID", "Event Type", "Title", "Detail", "Facility", "Medicine", "Created At"],
        rows=[
            [
                a.id,
                a.event_type,
                a.title,
                a.detail,
                a.facility_id,
                a.medicine_id,
                a.created_at.isoformat(),
            ]
            for a in logs.items
        ],
        row_count=len(logs.items),
    )


def export_report_csv(
    db: Session,
    *,
    kind: ReportKind,
    reference_date: date,
) -> tuple[str, str]:
    """Render formula-safe CSV string and filename for a validated operational report kind."""
    summary = build_report_summary(db, kind=kind, reference_date=reference_date)
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow([_sanitize_csv_cell(c) for c in summary.columns])
    for row in summary.rows:
        writer.writerow([_sanitize_csv_cell(cell) for cell in row])
    filename = f"stock-sense-{kind.replace('_', '-')}-{reference_date.isoformat()}.csv"
    return filename, buf.getvalue()


def get_safe_settings_info(db: Session) -> SettingsInfoResponse:
    """Return non-secret application and supply-policy metadata."""
    latest_daily = db.scalar(select(func.max(DailyConsumption.date))) or settings.snapshot_date
    current_cal = date.today()
    staleness = max(0, (current_cal - latest_daily).days)
    return SettingsInfoResponse(
        app_name=settings.app_name,
        app_version=settings.app_version,
        environment=settings.environment,
        read_only_mode=settings.read_only_mode,
        snapshot_date=settings.snapshot_date,
        current_calendar_date=current_cal,
        data_staleness_days=staleness,
        history_days=settings.history_days,
        dataset_name=settings.dataset_name,
        dataset_version=settings.dataset_version,
        transfer_safety_margin_days=TRANSFER_EXPIRY_SAFETY_MARGIN_DAYS,
        default_safety_buffer_days=14,
        default_target_coverage_days=28,
        default_expiry_alert_days=60,
    )
