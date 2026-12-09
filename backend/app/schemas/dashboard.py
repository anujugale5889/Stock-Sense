"""Pydantic schemas for dashboard overview and snapshot status endpoints."""

from datetime import date, datetime
from typing import Literal

from app.schemas.common import StrictSchema

AlertSeverity = Literal["Critical", "High", "Medium", "Low"]
AlertKind = Literal["open_stockout", "near_expiry", "quarantined_batch", "delayed_purchase_order"]


class OverviewKpis(StrictSchema):
    """Operational KPI block anchored strictly to database records."""

    total_medicines: int
    total_categories: int
    total_facilities: int
    total_physical_units: int
    total_usable_units: int
    total_reserved_units: int
    total_quarantined_units: int
    usable_stock_pct: float | None
    at_risk_medicines: int | None
    critical_medicines: int | None
    near_expiry_batches: int
    quarantined_batches: int
    open_stockout_events: int
    open_purchase_orders: int
    in_transit_transfers: int


class RiskDistribution(StrictSchema):
    """Counts of medicines by operationally derived risk tier."""

    critical: int
    high: int
    medium: int
    low: int
    unavailable: int


class CategoryCoverageItem(StrictSchema):
    """Category-level operational stock vs target coverage derived from ORM policies."""

    category: str
    medicine_count: int
    usable_units: int
    physical_units: int
    target_stock_units: int | None
    coverage_vs_target_pct: float | None


class DashboardAlertItem(StrictSchema):
    """Operational alert generated strictly from stockout, batch, or PO tables."""

    id: str
    kind: AlertKind
    severity: AlertSeverity
    title: str
    detail: str
    facility_id: str | None
    medicine_id: str | None
    event_date: date


class RecentActivityItem(StrictSchema):
    """Serialized audit log entry for dashboard display."""

    id: int
    event_type: str
    title: str
    detail: str
    facility_id: str | None
    medicine_id: str | None
    created_at: datetime


class DashboardOverviewResponse(StrictSchema):
    """Complete operational overview payload for GET /api/dashboard/overview."""

    snapshot_date: date
    reference_date: date
    is_populated: bool
    kpis: OverviewKpis
    risk_distribution: RiskDistribution
    category_coverage: list[CategoryCoverageItem]
    alerts: list[DashboardAlertItem]
    recent_activity: list[RecentActivityItem]


class SnapshotStatusResponse(StrictSchema):
    """Operational database readiness summary for GET /api/dashboard/snapshot-status."""

    status: Literal["ready", "empty"]
    snapshot_date: date
    latest_daily_date: date | None
    earliest_daily_date: date | None
    history_days_present: int
    facilities_count: int
    suppliers_count: int
    medicines_count: int
    active_batches_count: int
    open_stockout_events_count: int
    is_populated: bool
