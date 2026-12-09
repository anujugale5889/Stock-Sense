"""Operational stock, consumption baseline, and reference queries using ORM helpers."""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.models import (
    DailyConsumption,
    Facility,
    InventoryBatch,
    Medicine,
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


def derive_risk_tier(
    *,
    usable_stock: int,
    coverage_days: float | None,
    safety_buffer_days: int,
    target_coverage_days: int,
    has_open_stockout: bool,
) -> RiskTier | None:
    """Derive operational risk tier from coverage vs ORM medicine buffer policies."""
    if coverage_days is None:
        return None
    if has_open_stockout or usable_stock == 0 or coverage_days < safety_buffer_days:
        return "Critical"
    midpoint = (safety_buffer_days + target_coverage_days) / 2.0
    if coverage_days < midpoint:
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
