"""Operational dashboard overview and snapshot readiness services."""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.models import (
    ActivityLog,
    DailyConsumption,
    Facility,
    InventoryBatch,
    Medicine,
    PurchaseOrder,
    StockoutEvent,
    StockTransfer,
    Supplier,
)
from app.schemas.dashboard import (
    CategoryCoverageItem,
    DashboardAlertItem,
    DashboardOverviewResponse,
    OverviewKpis,
    RecentActivityItem,
    RiskDistribution,
    SnapshotStatusResponse,
)
from app.services.stock_metrics import build_medicine_summaries, list_facilities


def get_snapshot_status(db: Session) -> SnapshotStatusResponse:
    """Return read-only operational database population and snapshot bounds."""
    facilities_count = int(db.scalar(select(func.count(Facility.id))) or 0)
    suppliers_count = int(db.scalar(select(func.count(Supplier.id))) or 0)
    medicines_count = int(db.scalar(select(func.count(Medicine.id))) or 0)
    active_batches_count = int(
        db.scalar(
            select(func.count(InventoryBatch.id)).where(
                InventoryBatch.status == "active",
                InventoryBatch.quantity_on_hand > 0,
            )
        )
        or 0
    )
    open_stockout_events_count = int(
        db.scalar(select(func.count(StockoutEvent.id)).where(StockoutEvent.end_date.is_(None)))
        or 0
    )

    earliest_daily_date, latest_daily_date, distinct_days = db.execute(
        select(
            func.min(DailyConsumption.date),
            func.max(DailyConsumption.date),
            func.count(func.distinct(DailyConsumption.date)),
        )
    ).one()

    is_populated = facilities_count > 0 and medicines_count > 0 and suppliers_count > 0
    return SnapshotStatusResponse(
        status="ready" if is_populated else "empty",
        snapshot_date=settings.snapshot_date,
        latest_daily_date=latest_daily_date,
        earliest_daily_date=earliest_daily_date,
        history_days_present=int(distinct_days or 0),
        facilities_count=facilities_count,
        suppliers_count=suppliers_count,
        medicines_count=medicines_count,
        active_batches_count=active_batches_count,
        open_stockout_events_count=open_stockout_events_count,
        is_populated=is_populated,
    )


def get_dashboard_overview(
    db: Session,
    *,
    reference_date: date,
) -> DashboardOverviewResponse:
    """Assemble operational overview KPIs, risk distribution, alerts, and activity."""
    medicines = build_medicine_summaries(db, reference_date=reference_date)
    facilities = list_facilities(db, reference_date=reference_date)

    total_phys = sum(m.physical_stock for m in medicines)
    total_usable = sum(m.usable_stock for m in medicines)
    total_reserved = sum(m.reserved_stock for m in medicines)
    total_quarantined = sum(m.quarantined_stock for m in medicines)
    usable_pct = round(100.0 * total_usable / total_phys, 1) if total_phys > 0 else None

    critical_count = sum(1 for m in medicines if m.risk_tier == "Critical")
    high_count = sum(1 for m in medicines if m.risk_tier == "High")
    medium_count = sum(1 for m in medicines if m.risk_tier == "Medium")
    low_count = sum(1 for m in medicines if m.risk_tier == "Low")
    unavailable_count = sum(1 for m in medicines if m.risk_tier is None)
    classified_count = len(medicines) - unavailable_count

    med_alert_days = {m.id: m.expiry_alert_days for m in medicines}
    med_names = {m.id: m.name for m in medicines}

    active_batches = db.scalars(
        select(InventoryBatch)
        .where(
            InventoryBatch.status == "active",
            InventoryBatch.quantity_on_hand > 0,
            InventoryBatch.received_date <= reference_date,
            InventoryBatch.expiry_date > reference_date,
        )
        .order_by(InventoryBatch.expiry_date, InventoryBatch.id)
    ).all()
    near_expiry_list = [
        b
        for b in active_batches
        if b.medicine_id in med_alert_days
        and b.expiry_date <= reference_date + timedelta(days=med_alert_days[b.medicine_id])
    ]

    quarantined_list = db.scalars(
        select(InventoryBatch)
        .where(
            InventoryBatch.status == "quarantined",
            InventoryBatch.quantity_on_hand > 0,
            InventoryBatch.received_date <= reference_date,
            (
                InventoryBatch.quarantined_at.is_(None)
                | (InventoryBatch.quarantined_at <= reference_date)
            ),
        )
        .order_by(InventoryBatch.id)
    ).all()

    open_stockouts = db.scalars(
        select(StockoutEvent)
        .where(
            StockoutEvent.end_date.is_(None),
            StockoutEvent.start_date <= reference_date,
        )
        .order_by(StockoutEvent.start_date.desc(), StockoutEvent.id)
    ).all()

    open_pos = db.scalars(
        select(PurchaseOrder)
        .where(
            PurchaseOrder.status.in_(("ordered", "in_transit", "delayed")),
            PurchaseOrder.ordered_date <= reference_date,
        )
        .order_by(PurchaseOrder.ordered_date.desc(), PurchaseOrder.id)
    ).all()

    in_transit_transfers_count = int(
        db.scalar(
            select(func.count(StockTransfer.id)).where(StockTransfer.status == "in_transit")
        )
        or 0
    )

    # Group category coverage strictly from medicines with valid operational targets
    by_category: dict[str, dict[str, int]] = {}
    for m in medicines:
        bucket = by_category.setdefault(
            m.category,
            {
                "medicine_count": 0,
                "usable_units": 0,
                "physical_units": 0,
                "target_sum": 0,
                "usable_with_target": 0,
                "has_target": 0,
            },
        )
        bucket["medicine_count"] += 1
        bucket["usable_units"] += m.usable_stock
        bucket["physical_units"] += m.physical_stock
        if m.target_stock_units is not None and m.target_stock_units > 0:
            bucket["has_target"] += 1
            bucket["target_sum"] += m.target_stock_units
            bucket["usable_with_target"] += min(m.usable_stock, m.target_stock_units)

    category_coverage: list[CategoryCoverageItem] = []
    for cat in sorted(by_category):
        b = by_category[cat]
        target_total = b["target_sum"] if b["has_target"] > 0 else None
        cov_pct = (
            round(100.0 * b["usable_with_target"] / b["target_sum"], 1)
            if (target_total is not None and b["target_sum"] > 0)
            else None
        )
        category_coverage.append(
            CategoryCoverageItem(
                category=cat,
                medicine_count=b["medicine_count"],
                usable_units=b["usable_units"],
                physical_units=b["physical_units"],
                target_stock_units=target_total,
                coverage_vs_target_pct=cov_pct,
            )
        )

    # Operational alerts from open stockouts, delayed POs, near-expiry, and quarantined lots
    alerts: list[DashboardAlertItem] = []
    for ev in open_stockouts:
        alerts.append(
            DashboardAlertItem(
                id=f"stockout-{ev.id}",
                kind="open_stockout",
                severity="Critical",
                title=f"{med_names.get(ev.medicine_id, ev.medicine_id)} out of usable stock at {ev.facility_id}",
                detail=f"Cause: {ev.cause} · {ev.stockout_days} day(s)",
                facility_id=ev.facility_id,
                medicine_id=ev.medicine_id,
                event_date=ev.start_date,
            )
        )
    for po in open_pos:
        if po.status == "delayed":
            alerts.append(
                DashboardAlertItem(
                    id=f"po-{po.id}",
                    kind="delayed_purchase_order",
                    severity="High",
                    title=f"Delayed supplier PO {po.order_number}",
                    detail=f"{po.quantity_ordered} units {med_names.get(po.medicine_id, po.medicine_id)} expected {po.expected_delivery_date.isoformat()}",
                    facility_id=po.facility_id,
                    medicine_id=po.medicine_id,
                    event_date=po.expected_delivery_date,
                )
            )
    for batch in near_expiry_list[:5]:
        days_left = (batch.expiry_date - reference_date).days
        alerts.append(
            DashboardAlertItem(
                id=f"expiry-{batch.id}",
                kind="near_expiry",
                severity="Medium" if days_left > 30 else "High",
                title=f"{med_names.get(batch.medicine_id, batch.medicine_id)} batch nearing expiry",
                detail=f"{batch.quantity_on_hand} units · {batch.batch_number} expires {batch.expiry_date.isoformat()}",
                facility_id=batch.facility_id,
                medicine_id=batch.medicine_id,
                event_date=batch.expiry_date,
            )
        )
    for q_batch in quarantined_list[:5]:
        alerts.append(
            DashboardAlertItem(
                id=f"quarantine-{q_batch.id}",
                kind="quarantined_batch",
                severity="Medium",
                title=f"{med_names.get(q_batch.medicine_id, q_batch.medicine_id)} batch quarantined",
                detail=f"{q_batch.quantity_on_hand} units held in {q_batch.batch_number}",
                facility_id=q_batch.facility_id,
                medicine_id=q_batch.medicine_id,
                event_date=q_batch.quarantined_at or q_batch.received_date,
            )
        )

    severity_order = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3}
    alerts.sort(key=lambda a: (severity_order[a.severity], a.id))

    recent_logs = db.scalars(
        select(ActivityLog).order_by(ActivityLog.created_at.desc(), ActivityLog.id.desc()).limit(10)
    ).all()
    recent_activity = [
        RecentActivityItem(
            id=log.id,
            event_type=log.event_type,
            title=log.title,
            detail=log.detail,
            facility_id=log.facility_id,
            medicine_id=log.medicine_id,
            created_at=log.created_at,
        )
        for log in recent_logs
    ]

    is_populated = len(medicines) > 0 and len(facilities) > 0
    return DashboardOverviewResponse(
        snapshot_date=settings.snapshot_date,
        reference_date=reference_date,
        is_populated=is_populated,
        kpis=OverviewKpis(
            total_medicines=len(medicines),
            total_categories=len(by_category),
            total_facilities=len(facilities),
            total_physical_units=total_phys,
            total_usable_units=total_usable,
            total_reserved_units=total_reserved,
            total_quarantined_units=total_quarantined,
            usable_stock_pct=usable_pct,
            at_risk_medicines=(critical_count + high_count) if classified_count > 0 else None,
            critical_medicines=critical_count if classified_count > 0 else None,
            near_expiry_batches=len(near_expiry_list),
            quarantined_batches=len(quarantined_list),
            open_stockout_events=len(open_stockouts),
            open_purchase_orders=len(open_pos),
            in_transit_transfers=in_transit_transfers_count,
        ),
        risk_distribution=RiskDistribution(
            critical=critical_count,
            high=high_count,
            medium=medium_count,
            low=low_count,
            unavailable=unavailable_count,
        ),
        category_coverage=category_coverage,
        alerts=alerts,
        recent_activity=recent_activity,
    )
