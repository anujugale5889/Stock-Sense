"""Pydantic schemas for activity logs, operational reports, and safe settings metadata."""

from datetime import date, datetime
from typing import Any, Literal

from app.schemas.common import StrictSchema

ReportKind = Literal[
    "inventory_snapshot",
    "demand_summary",
    "stockout_summary",
    "expiry_summary",
    "procurement_draft",
    "redistribution_summary",
    "activity_log",
]


class ActivityLogOut(StrictSchema):
    """Operational audit trail row."""

    id: int
    event_type: str
    title: str
    detail: str
    facility_id: str | None
    medicine_id: str | None
    created_at: datetime


class ActivityLogListResponse(StrictSchema):
    """Paginated activity log response."""

    total: int
    limit: int
    offset: int
    items: list[ActivityLogOut]


class ReportSummaryResponse(StrictSchema):
    """Operational report summary & tabular rows ready for viewing or CSV export."""

    kind: ReportKind
    title: str
    reference_date: date
    columns: list[str]
    rows: list[list[Any]]
    row_count: int


class SettingsInfoResponse(StrictSchema):
    """Safe non-secret application and policy reference metadata."""

    app_name: str
    app_version: str
    environment: str
    read_only_mode: bool
    snapshot_date: date
    current_calendar_date: date
    data_staleness_days: int
    history_days: int
    dataset_name: str
    dataset_version: str
    transfer_safety_margin_days: int
    default_safety_buffer_days: int
    default_target_coverage_days: int
    default_expiry_alert_days: int
