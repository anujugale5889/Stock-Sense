"""Operational stock, consumption baseline, and reference queries using ORM helpers."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import groupby

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.models import (
    DailyConsumption,
    Facility,
    InventoryBatch,
    Medicine,
    PurchaseOrder,
    StockTransfer,
    StockoutEvent,
    Supplier,
    calculate_physical_stock,
    calculate_usable_stock,
)
from app.schemas.common import RiskTier
from app.schemas.inventory import (
    FacilityMedicinePosition,
    FacilityStockSummary,
    MedicineNetworkSummary,
    SupplierSummary,
)

MIN_UNCENSORED_OBSERVATIONS = 3
TRAILING_DEMAND_WINDOW_DAYS = 28
DEFAULT_TRANSIT_DAYS = {"phc-01": 1, "phc-02": 1, "phc-03": 1, "phc-04": 2}


@dataclass(frozen=True)
class IncomingSupplySummary:
    """Reference-date supply pipeline classified by whether it can prevent depletion."""

    purchase_orders_on_time: int = 0
    purchase_orders_overdue: int = 0
    purchase_orders_after_depletion: int = 0
    purchase_orders_unverified: int = 0
    purchase_orders_received: int = 0
    purchase_orders_cancelled: int = 0
    purchase_orders_future_created: int = 0
    transfers_on_time: int = 0
    transfers_overdue: int = 0
    transfers_after_depletion: int = 0
    transfers_unverified: int = 0
    transfers_proposed: int = 0
    transfers_completed: int = 0
    transfers_rejected: int = 0
    transfers_future_created: int = 0

    @property
    def available_before_depletion(self) -> int:
        return self.purchase_orders_on_time + self.transfers_on_time

    @property
    def outstanding_purchase_order_units(self) -> int:
        return (
            self.purchase_orders_on_time
            + self.purchase_orders_overdue
            + self.purchase_orders_after_depletion
            + self.purchase_orders_unverified
        )

    @property
    def pending_transfer_units(self) -> int:
        return (
            self.transfers_on_time
            + self.transfers_overdue
            + self.transfers_after_depletion
            + self.transfers_unverified
        )


def assess_incoming_supply(
    *,
    usable_stock: int,
    daily_rate: float | None,
    reference_date: date,
    purchase_orders: Iterable[PurchaseOrder] = (),
    transfers: Iterable[StockTransfer] = (),
    transit_days_by_facility: Mapping[str, int] = DEFAULT_TRANSIT_DAYS,
) -> IncomingSupplySummary:
    """Count only dated supply expected to arrive before stock depletion.

    Transfers without a dispatch timestamp remain unverified. Their ETA is estimated
    from the existing destination transit-day policy; it is not represented as a
    delivery confirmation.
    """
    counts = {
        "purchase_orders_on_time": 0,
        "purchase_orders_overdue": 0,
        "purchase_orders_after_depletion": 0,
        "purchase_orders_unverified": 0,
        "purchase_orders_received": 0,
        "purchase_orders_cancelled": 0,
        "purchase_orders_future_created": 0,
        "transfers_on_time": 0,
        "transfers_overdue": 0,
        "transfers_after_depletion": 0,
        "transfers_unverified": 0,
        "transfers_proposed": 0,
        "transfers_completed": 0,
        "transfers_rejected": 0,
        "transfers_future_created": 0,
    }
    scheduled: list[tuple[date, str, int]] = []

    for po in purchase_orders:
        outstanding = outstanding_po_quantity(po)
        if po.status == "delivered":
            delivery_date = po.actual_delivery_date
            if delivery_date is not None and delivery_date <= reference_date:
                counts["purchase_orders_received"] += (
                    po.quantity_delivered or po.quantity_ordered
                )
                continue
            if delivery_date is None:
                if po.ordered_date > reference_date or po.created_at.date() > reference_date:
                    counts["purchase_orders_future_created"] += po.quantity_ordered
                else:
                    counts["purchase_orders_unverified"] += po.quantity_ordered
                continue
            outstanding = po.quantity_ordered
        if po.ordered_date > reference_date or po.created_at.date() > reference_date:
            counts["purchase_orders_future_created"] += outstanding or po.quantity_ordered
            continue
        if po.status == "cancelled":
            counts["purchase_orders_cancelled"] += po.quantity_ordered
            continue
        if outstanding <= 0 or po.status not in (
            "ordered",
            "in_transit",
            "delayed",
            "delivered",
        ):
            continue
        if po.expected_delivery_date < reference_date:
            counts["purchase_orders_overdue"] += outstanding
        elif po.expected_delivery_date == reference_date or daily_rate is None or daily_rate <= 0:
            counts["purchase_orders_unverified"] += outstanding
        else:
            scheduled.append((po.expected_delivery_date, "purchase_orders", outstanding))

    for transfer in transfers:
        if transfer.requested_at.date() > reference_date:
            counts["transfers_future_created"] += transfer.quantity
            continue
        if transfer.status == "recommended":
            counts["transfers_proposed"] += transfer.quantity
            continue
        if transfer.status == "rejected":
            counts["transfers_rejected"] += transfer.quantity
            continue

        dispatched_on = (
            transfer.dispatched_at.date() if transfer.dispatched_at is not None else None
        )
        if transfer.status == "completed":
            if transfer.completed_at is not None and transfer.completed_at.date() <= reference_date:
                counts["transfers_completed"] += transfer.quantity
                continue
            if dispatched_on is None or dispatched_on > reference_date:
                counts["transfers_unverified"] += transfer.quantity
                continue
        elif transfer.status not in ("authorised", "in_transit"):
            continue
        elif transfer.authorised_at is None or transfer.authorised_at.date() > reference_date:
            counts["transfers_unverified"] += transfer.quantity
            continue
        elif dispatched_on is None or dispatched_on > reference_date:
            counts["transfers_unverified"] += transfer.quantity
            continue

        if dispatched_on is None:
            counts["transfers_unverified"] += transfer.quantity
            continue
        arrival_date = dispatched_on + timedelta(
            days=max(1, transit_days_by_facility.get(transfer.target_facility_id, 1))
        )
        if arrival_date <= reference_date:
            counts["transfers_overdue"] += transfer.quantity
        elif daily_rate is None or daily_rate <= 0:
            counts["transfers_unverified"] += transfer.quantity
        else:
            scheduled.append((arrival_date, "transfers", transfer.quantity))

    if daily_rate is None or daily_rate <= 0:
        for _, source, units in scheduled:
            counts[f"{source}_unverified"] += units
    else:
        remaining_stock = float(usable_stock)
        last_arrival = reference_date
        for arrival_date, arrivals in groupby(
            sorted(scheduled), key=lambda item: item[0]
        ):
            same_day_arrivals = list(arrivals)
            remaining_stock -= daily_rate * (arrival_date - last_arrival).days
            if remaining_stock <= 0:
                for _, source, units in same_day_arrivals:
                    counts[f"{source}_after_depletion"] += units
                continue
            for _, source, units in same_day_arrivals:
                counts[f"{source}_on_time"] += units
                remaining_stock += units
            last_arrival = arrival_date

    return IncomingSupplySummary(**counts)


def describe_incoming_supply(summary: IncomingSupplySummary) -> str:
    """Explain which pipeline units were and were not counted toward shortage cover."""
    return (
        "Supply timing: "
        f"{summary.purchase_orders_on_time} PO and {summary.transfers_on_time} transfer units "
        "are estimated to arrive before depletion; "
        f"{summary.purchase_orders_overdue} PO and {summary.transfers_overdue} transfer units are overdue; "
        f"{summary.purchase_orders_after_depletion} PO and {summary.transfers_after_depletion} transfer units "
        "are scheduled after depletion; "
        f"{summary.purchase_orders_unverified} PO and {summary.transfers_unverified} transfer units have "
        "unverified timing. "
        f"{summary.purchase_orders_future_created} PO and {summary.transfers_future_created} transfer units "
        "were created after the reference date and are excluded. "
        f"{summary.purchase_orders_received} received PO units, {summary.purchase_orders_cancelled} currently "
        f"cancelled PO units, {summary.transfers_completed} completed transfer units, and "
        f"{summary.transfers_rejected} currently rejected transfer units are excluded. "
        "Cancellation/rejection timestamps are not stored, so historical status at the reference date cannot be reconstructed."
    )


class ApiDomainError(Exception):
    """Structured API domain error raised by operational services."""

    def __init__(
        self,
        *,
        status_code: int,
        code: str,
        message: str,
        detail: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.detail = detail


def resolve_reference_date(reference_date: date | None) -> date:
    """Return explicit reference_date or default to settings.snapshot_date."""
    return reference_date if reference_date is not None else settings.snapshot_date


def outstanding_po_quantity(po: PurchaseOrder) -> int:
    """Return genuinely outstanding units for open/in-flight purchase orders."""
    if po.status in ("ordered", "in_transit", "delayed"):
        return max(0, po.quantity_ordered - (po.quantity_delivered or 0))
    return 0


def derive_risk_tier(
    *,
    usable_stock: int,
    coverage_days: float | None,
    safety_buffer_days: int,
    target_coverage_days: int,
    has_open_stockout: bool,
    effective_coverage_days: float | None = None,
    confirmed_incoming_units: int = 0,
    supplier_lead_time_days: int | None = None,
    zero_stock_is_critical: bool = True,
) -> RiskTier | None:
    """Derive operational risk tier from usable cover, open events, incoming supply, and lead time."""
    if has_open_stockout:
        return "Critical"
    if usable_stock == 0 and zero_stock_is_critical:
        return "Critical"
    if coverage_days is None:
        return None
    if coverage_days < safety_buffer_days:
        if (
            confirmed_incoming_units > 0
            and effective_coverage_days is not None
            and effective_coverage_days >= safety_buffer_days
        ):
            return "High"
        return "Critical"
    midpoint = (safety_buffer_days + target_coverage_days) / 2.0
    if coverage_days < midpoint:
        return "High"
    if (
        confirmed_incoming_units == 0
        and supplier_lead_time_days is not None
        and coverage_days < supplier_lead_time_days
    ):
        return "High"
    if coverage_days < target_coverage_days:
        return "Medium"
    return "Low"


def assess_baseline_eligibility(
    *,
    rows: list[DailyConsumption],
    facility_types: dict[str, str],
    stockouts_by_key: dict[tuple[str, str], list[tuple[date, date | None]]],
    window_start: date,
    reference_date: date,
) -> list[tuple[DailyConsumption, bool, str | None]]:
    """Apply conservative operational heuristics to classify baseline observation eligibility.

    These rules are operational heuristics only (not proof of uncensored true demand):
    excludes non-dispensing depots, zero usable closing stock days, stockout event
    overlaps, and post-stockout recovery boundary days where opening stock was depleted.
    """
    prev_usable_by_key_date: dict[tuple[str, str, date], int] = {
        (r.facility_id, r.medicine_id, r.date): r.usable_closing_stock for r in rows
    }
    assessed: list[tuple[DailyConsumption, bool, str | None]] = []
    for r in rows:
        if r.date < window_start or r.date > reference_date:
            continue
        fac_type = facility_types.get(r.facility_id, "phc")
        if fac_type != "phc":
            assessed.append((r, False, "non_dispensing_depot"))
            continue
        if r.usable_closing_stock <= 0:
            assessed.append((r, False, "zero_usable_closing_stock"))
            continue
        intervals = stockouts_by_key.get((r.facility_id, r.medicine_id), ())
        if any(s_d <= r.date <= (e_d or reference_date) for s_d, e_d in intervals):
            assessed.append((r, False, "stockout_event_overlap"))
            continue
        prev_day = r.date - timedelta(days=1)
        prev_usable = prev_usable_by_key_date.get((r.facility_id, r.medicine_id, prev_day))
        if prev_usable is not None and prev_usable == 0:
            assessed.append((r, False, "post_stockout_recovery_boundary"))
            continue
        assessed.append((r, True, None))
    return assessed


def compute_trailing_uncensored_rates(
    db: Session,
    *,
    reference_date: date,
) -> dict[tuple[str, str], tuple[float | None, int]]:
    """Compute trailing 28-day heuristic baseline dispensing mean per (facility_id, medicine_id)."""
    window_start = reference_date - timedelta(days=TRAILING_DEMAND_WINDOW_DAYS - 1)
    fetch_start = window_start - timedelta(days=1)
    rows = db.scalars(
        select(DailyConsumption)
        .where(
            DailyConsumption.date >= fetch_start,
            DailyConsumption.date <= reference_date,
        )
        .order_by(DailyConsumption.facility_id, DailyConsumption.medicine_id, DailyConsumption.date)
    ).all()

    fac_types = {f.id: f.facility_type for f in db.scalars(select(Facility)).all()}
    stockouts_by_key: dict[tuple[str, str], list[tuple[date, date | None]]] = {}
    for ev in db.scalars(
        select(StockoutEvent).where(StockoutEvent.start_date <= reference_date)
    ).all():
        stockouts_by_key.setdefault((ev.facility_id, ev.medicine_id), []).append(
            (ev.start_date, ev.end_date)
        )

    assessed = assess_baseline_eligibility(
        rows=list(rows),
        facility_types=fac_types,
        stockouts_by_key=stockouts_by_key,
        window_start=window_start,
        reference_date=reference_date,
    )

    grouped: dict[tuple[str, str], list[int]] = {}
    for r, eligible, _reason in assessed:
        if eligible:
            grouped.setdefault((r.facility_id, r.medicine_id), []).append(int(r.units_dispensed))

    result: dict[tuple[str, str], tuple[float | None, int]] = {}
    for key, values in grouped.items():
        count = len(values)
        if count >= MIN_UNCENSORED_OBSERVATIONS:
            result[key] = (sum(values) / count, count)
        else:
            result[key] = (None, count)
    return result


def list_suppliers(
    db: Session,
    *,
    include_inactive: bool = False,
) -> list[SupplierSummary]:
    """Return deterministically ordered suppliers with linked medicine counts."""
    med_counts = {
        sup_id: int(cnt)
        for sup_id, cnt in db.execute(
            select(Medicine.preferred_supplier_id, func.count(Medicine.id)).group_by(
                Medicine.preferred_supplier_id
            )
        ).all()
    }
    stmt = select(Supplier).order_by(Supplier.id)
    if not include_inactive:
        stmt = stmt.where(Supplier.is_active.is_(True))
    suppliers = db.scalars(stmt).all()
    return [
        SupplierSummary(
            id=sup.id,
            code=sup.code,
            name=sup.name,
            region=sup.region,
            expected_lead_time_days=sup.expected_lead_time_days,
            lead_time_std_days=sup.lead_time_std_days,
            is_active=sup.is_active,
            medicine_count=med_counts.get(sup.id, 0),
            created_at=sup.created_at,
        )
        for sup in suppliers
    ]


def list_facilities(
    db: Session,
    *,
    reference_date: date,
    facility_type: str | None = None,
    include_inactive: bool = False,
) -> list[FacilityStockSummary]:
    """Return facilities ordered deterministically with stock aggregated via model helpers."""
    stmt = select(Facility).order_by(Facility.id)
    if facility_type is not None:
        stmt = stmt.where(Facility.facility_type == facility_type)
    if not include_inactive:
        stmt = stmt.where(Facility.is_active.is_(True))
    facilities = db.scalars(stmt).all()
    if not facilities:
        return []

    medicines = db.scalars(select(Medicine).order_by(Medicine.id)).all()
    all_batches = db.scalars(select(InventoryBatch)).all()
    batches_by_fac: dict[str, list[InventoryBatch]] = {}
    for batch in all_batches:
        batches_by_fac.setdefault(batch.facility_id, []).append(batch)

    open_stockout_counts = {
        fac_id: int(cnt)
        for fac_id, cnt in db.execute(
            select(StockoutEvent.facility_id, func.count(StockoutEvent.id))
            .where(
                StockoutEvent.end_date.is_(None),
                StockoutEvent.start_date <= reference_date,
            )
            .group_by(StockoutEvent.facility_id)
        ).all()
    }

    summaries: list[FacilityStockSummary] = []
    for fac in facilities:
        fac_batches = batches_by_fac.get(fac.id, [])
        physical = sum(
            calculate_physical_stock(
                fac_batches,
                facility_id=fac.id,
                medicine_id=med.id,
                reference_date=reference_date,
            )
            for med in medicines
        )
        usable = sum(
            calculate_usable_stock(
                fac_batches,
                facility_id=fac.id,
                medicine_id=med.id,
                reference_date=reference_date,
            )
            for med in medicines
        )
        reserved = sum(
            b.quantity_reserved for b in fac_batches if b.received_date <= reference_date
        )
        quarantined = sum(
            b.quantity_on_hand
            for b in fac_batches
            if b.status == "quarantined"
            and b.received_date <= reference_date
            and (b.quarantined_at is None or b.quarantined_at <= reference_date)
        )
        active_batch_count = sum(
            1 for b in fac_batches if b.is_usable_on(reference_date) and b.quantity_on_hand > 0
        )
        summaries.append(
            FacilityStockSummary(
                id=fac.id,
                code=fac.code,
                name=fac.name,
                facility_type=fac.facility_type,  # type: ignore[arg-type]
                parent_facility_id=fac.parent_facility_id,
                region=fac.region,
                is_active=fac.is_active,
                physical_stock=physical,
                usable_stock=usable,
                reserved_stock=reserved,
                quarantined_stock=quarantined,
                active_batch_count=active_batch_count,
                open_stockout_count=open_stockout_counts.get(fac.id, 0),
                created_at=fac.created_at,
            )
        )
    return summaries


def build_medicine_summaries(
    db: Session,
    *,
    reference_date: date,
    category: str | None = None,
    risk_tier: RiskTier | None = None,
) -> list[MedicineNetworkSummary]:
    """Build deterministic network and facility-level medicine summaries."""
    med_stmt = select(Medicine).order_by(Medicine.id)
    if category is not None:
        med_stmt = med_stmt.where(func.lower(Medicine.category) == category.strip().lower())
    medicines = db.scalars(med_stmt).all()
    if not medicines:
        return []

    facilities = db.scalars(
        select(Facility).where(Facility.is_active.is_(True)).order_by(Facility.id)
    ).all()
    supplier_names = {
        sup.id: sup.name for sup in db.scalars(select(Supplier).order_by(Supplier.id)).all()
    }
    all_batches = db.scalars(select(InventoryBatch).order_by(InventoryBatch.id)).all()
    batches_by_med: dict[str, list[InventoryBatch]] = {}
    batches_by_fac_med: dict[tuple[str, str], list[InventoryBatch]] = {}
    for batch in all_batches:
        batches_by_med.setdefault(batch.medicine_id, []).append(batch)
        batches_by_fac_med.setdefault((batch.facility_id, batch.medicine_id), []).append(batch)

    open_stockout_keys: dict[str, set[str]] = {}
    for fac_id, med_id in db.execute(
        select(StockoutEvent.facility_id, StockoutEvent.medicine_id).where(
            StockoutEvent.end_date.is_(None),
            StockoutEvent.start_date <= reference_date,
        )
    ).all():
        open_stockout_keys.setdefault(med_id, set()).add(fac_id)

    trailing_rates = compute_trailing_uncensored_rates(db, reference_date=reference_date)

    items: list[MedicineNetworkSummary] = []
    for med in medicines:
        med_batches = batches_by_med.get(med.id, [])
        open_facs = open_stockout_keys.get(med.id, set())

        positions: list[FacilityMedicinePosition] = []
        valid_phc_rates: list[float] = []
        for fac in facilities:
            fm_batches = batches_by_fac_med.get((fac.id, med.id), [])
            fac_phys = calculate_physical_stock(
                fm_batches,
                facility_id=fac.id,
                medicine_id=med.id,
                reference_date=reference_date,
            )
            fac_usable = calculate_usable_stock(
                fm_batches,
                facility_id=fac.id,
                medicine_id=med.id,
                reference_date=reference_date,
            )
            fac_reserved = sum(
                b.quantity_reserved for b in fm_batches if b.received_date <= reference_date
            )
            fac_quarantined = sum(
                b.quantity_on_hand
                for b in fm_batches
                if b.status == "quarantined"
                and b.received_date <= reference_date
                and (b.quarantined_at is None or b.quarantined_at <= reference_date)
            )

            if fac.facility_type == "phc":
                rate_raw, obs_days = trailing_rates.get((fac.id, med.id), (None, 0))
                fac_rate = round(rate_raw, 2) if rate_raw is not None else None
                if rate_raw is not None:
                    valid_phc_rates.append(rate_raw)
                fac_cov = (
                    round(fac_usable / rate_raw, 1)
                    if (rate_raw is not None and rate_raw > 0)
                    else None
                )
            else:
                fac_rate = None
                obs_days = 0
                fac_cov = None

            positions.append(
                FacilityMedicinePosition(
                    facility_id=fac.id,
                    facility_code=fac.code,
                    facility_name=fac.name,
                    facility_type=fac.facility_type,  # type: ignore[arg-type]
                    physical_stock=fac_phys,
                    usable_stock=fac_usable,
                    reserved_stock=fac_reserved,
                    quarantined_stock=fac_quarantined,
                    trailing_daily_use=fac_rate,
                    uncensored_days=obs_days,
                    coverage_days=fac_cov,
                    has_open_stockout=fac.id in open_facs,
                )
            )

        net_phys = sum(p.physical_stock for p in positions)
        net_usable = sum(p.usable_stock for p in positions)
        net_reserved = sum(p.reserved_stock for p in positions)
        net_quarantined = sum(p.quarantined_stock for p in positions)

        active_batches = sorted(
            [b for b in med_batches if b.is_usable_on(reference_date) and b.quantity_on_hand > 0],
            key=lambda b: (b.expiry_date, b.received_date, b.id),
        )
        quarantined_batches = [
            b
            for b in med_batches
            if b.status == "quarantined"
            and b.quantity_on_hand > 0
            and b.received_date <= reference_date
            and (b.quarantined_at is None or b.quarantined_at <= reference_date)
        ]

        earliest = active_batches[0] if active_batches else None
        net_daily = round(sum(valid_phc_rates), 2) if valid_phc_rates else None
        net_cov = (
            round(net_usable / net_daily, 1) if (net_daily is not None and net_daily > 0) else None
        )
        target_units = (
            round(net_daily * med.target_coverage_days)
            if (net_daily is not None and net_daily > 0)
            else None
        )
        derived_risk = derive_risk_tier(
            usable_stock=net_usable,
            coverage_days=net_cov,
            safety_buffer_days=med.safety_buffer_days,
            target_coverage_days=med.target_coverage_days,
            has_open_stockout=bool(open_facs),
            zero_stock_is_critical=(
                net_daily is not None
                or any(batch.received_date <= reference_date for batch in med_batches)
            ),
        )

        if risk_tier is not None and derived_risk != risk_tier:
            continue

        items.append(
            MedicineNetworkSummary(
                id=med.id,
                name=med.name,
                category=med.category,
                unit=med.unit,
                preferred_supplier_id=med.preferred_supplier_id,
                preferred_supplier_name=supplier_names.get(med.preferred_supplier_id, med.preferred_supplier_id),
                safety_buffer_days=med.safety_buffer_days,
                target_coverage_days=med.target_coverage_days,
                expiry_alert_days=med.expiry_alert_days,
                is_essential=med.is_essential,
                reference_date=reference_date,
                physical_stock=net_phys,
                usable_stock=net_usable,
                reserved_stock=net_reserved,
                quarantined_stock=net_quarantined,
                active_batch_count=len(active_batches),
                quarantined_batch_count=len(quarantined_batches),
                earliest_expiry_batch=earliest.batch_number if earliest else None,
                earliest_expiry_date=earliest.expiry_date if earliest else None,
                trailing_daily_use=net_daily,
                coverage_days=net_cov,
                target_stock_units=target_units,
                risk_tier=derived_risk,
                open_stockout_count=len(open_facs),
                facility_positions=positions,
            )
        )
    return items
