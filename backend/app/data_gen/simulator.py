"""Deterministic two-echelon healthcare supply-chain simulator.

Produces operational records for all 10 database tables plus an isolated
synthetic ground-truth DataFrame. Operational event lifecycles, cause
attribution, and estimated unmet units depend exclusively on observable
operational records and never inspect latent demand or ground truth.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import math
from typing import Any

import numpy as np
import pandas as pd

from app.data_gen.catalog import (
    CATALOG_VERSION,
    DEMAND_SPIKE_WINDOWS,
    DEPOT_SHORTAGE_WINDOWS,
    EXPIRY_SCENARIOS,
    FACILITIES,
    MEDICINES,
    SUPPLIER_DELAY_WINDOWS,
    SUPPLIERS,
    TRANSFER_SAFETY_MARGIN_DAYS,
    UNDER_ORDER_WINDOWS,
    FacilitySpec,
    MedicineSpec,
    SupplierSpec,
)

SIMULATOR_VERSION = "1.0.0"


def _sim_ts(day: date, hour: int = 12, minute: int = 0) -> datetime:
    """Return a deterministic UTC simulation timestamp for a calendar date."""
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=timezone.utc)


def _medicine_by_id(medicine_id: str) -> MedicineSpec:
    for med in MEDICINES:
        if med.id == medicine_id:
            return med
    raise KeyError(f"Unknown medicine_id: {medicine_id}")


def _facility_by_id(facility_id: str) -> FacilitySpec:
    for fac in FACILITIES:
        if fac.id == facility_id:
            return fac
    raise KeyError(f"Unknown facility_id: {facility_id}")


def _supplier_by_id(supplier_id: str) -> SupplierSpec:
    for sup in SUPPLIERS:
        if sup.id == supplier_id:
            return sup
    raise KeyError(f"Unknown supplier_id: {supplier_id}")


@dataclass
class BatchRecord:
    """Mutable simulation representation of an InventoryBatch row."""

    id: int
    facility_id: str
    medicine_id: str
    batch_number: str
    quantity_on_hand: int
    quantity_reserved: int
    expiry_date: date
    received_date: date
    status: str
    quarantined_at: date | None
    reviewed_at: datetime | None
    created_at: datetime
    updated_at: datetime

    def is_usable_on(self, reference_date: date) -> bool:
        """Return True iff batch is active, received, and unexpired on reference_date."""
        return (
            self.status == "active"
            and self.received_date <= reference_date
            and self.expiry_date > reference_date
        )

    def usable_quantity(self, reference_date: date) -> int:
        """Return unreserved usable units on reference_date."""
        if not self.is_usable_on(reference_date):
            return 0
        return max(0, self.quantity_on_hand - self.quantity_reserved)

    def to_dict(self) -> dict[str, Any]:
        """Serialize to column dictionary matching InventoryBatch ORM."""
        return {
            "id": self.id,
            "facility_id": self.facility_id,
            "medicine_id": self.medicine_id,
            "batch_number": self.batch_number,
            "quantity_on_hand": self.quantity_on_hand,
            "quantity_reserved": self.quantity_reserved,
            "expiry_date": self.expiry_date,
            "received_date": self.received_date,
            "status": self.status,
            "quarantined_at": self.quarantined_at,
            "reviewed_at": self.reviewed_at,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass
class DailyConsumptionRecord:
    """Operational daily stock accounting record (no latent demand fields)."""

    id: int
    facility_id: str
    medicine_id: str
    date: date
    opening_stock: int
    receipts: int
    transfers_in: int
    adjustment_gains: int
    units_dispensed: int
    transfers_out: int
    adjustment_losses: int
    closing_stock: int
    usable_closing_stock: int
    is_synthetic: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "facility_id": self.facility_id,
            "medicine_id": self.medicine_id,
            "date": self.date,
            "opening_stock": self.opening_stock,
            "receipts": self.receipts,
            "transfers_in": self.transfers_in,
            "adjustment_gains": self.adjustment_gains,
            "units_dispensed": self.units_dispensed,
            "transfers_out": self.transfers_out,
            "adjustment_losses": self.adjustment_losses,
            "closing_stock": self.closing_stock,
            "usable_closing_stock": self.usable_closing_stock,
            "is_synthetic": self.is_synthetic,
        }


@dataclass
class PurchaseOrderRecord:
    """Operational supplier purchase order record with internal scheduled arrival."""

    id: int
    order_number: str
    facility_id: str
    medicine_id: str
    supplier_id: str
    received_batch_id: int | None
    ordered_date: date
    expected_delivery_date: date
    actual_delivery_date: date | None
    quantity_ordered: int
    quantity_delivered: int | None
    status: str
    created_at: datetime
    scheduled_delivery_date: date | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "order_number": self.order_number,
            "facility_id": self.facility_id,
            "medicine_id": self.medicine_id,
            "supplier_id": self.supplier_id,
            "received_batch_id": self.received_batch_id,
            "ordered_date": self.ordered_date,
            "expected_delivery_date": self.expected_delivery_date,
            "actual_delivery_date": self.actual_delivery_date,
            "quantity_ordered": self.quantity_ordered,
            "quantity_delivered": self.quantity_delivered,
            "status": self.status,
            "created_at": self.created_at,
        }


@dataclass
class StockTransferRecord:
    """Operational inter-facility redistribution record."""

    id: int
    source_facility_id: str
    target_facility_id: str
    medicine_id: str
    source_batch_id: int | None
    destination_batch_id: int | None
    quantity: int
    status: str
    request_group_id: str | None
    authorised_by: str | None
    requested_at: datetime
    authorised_at: datetime | None
    dispatched_at: datetime | None
    completed_at: datetime | None
    scheduled_dispatch_date: date | None = None
    scheduled_arrival_date: date | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "source_facility_id": self.source_facility_id,
            "target_facility_id": self.target_facility_id,
            "medicine_id": self.medicine_id,
            "source_batch_id": self.source_batch_id,
            "destination_batch_id": self.destination_batch_id,
            "quantity": self.quantity,
            "status": self.status,
            "request_group_id": self.request_group_id,
            "authorised_by": self.authorised_by,
            "requested_at": self.requested_at,
            "authorised_at": self.authorised_at,
            "dispatched_at": self.dispatched_at,
            "completed_at": self.completed_at,
        }


@dataclass
class StockoutEventRecord:
    """Operational inventory-depletion event record."""

    id: int
    facility_id: str
    medicine_id: str
    start_date: date
    end_date: date | None
    stockout_days: int
    estimated_unmet_units: int | None
    cause: str
    notes: str | None
    created_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "facility_id": self.facility_id,
            "medicine_id": self.medicine_id,
            "start_date": self.start_date,
            "end_date": self.end_date,
            "stockout_days": self.stockout_days,
            "estimated_unmet_units": self.estimated_unmet_units,
            "cause": self.cause,
            "notes": self.notes,
            "created_at": self.created_at,
        }


@dataclass
class ProcurementDraftRecord:
    """Operational procurement/redistribution draft item."""

    id: int
    facility_id: str
    medicine_id: str
    source_facility_id: str | None
    action_type: str
    recommended_units: int
    draft_units: int
    status: str
    updated_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "facility_id": self.facility_id,
            "medicine_id": self.medicine_id,
            "source_facility_id": self.source_facility_id,
            "action_type": self.action_type,
            "recommended_units": self.recommended_units,
            "draft_units": self.draft_units,
            "status": self.status,
            "updated_at": self.updated_at,
        }


@dataclass
class ActivityLogRecord:
    """Operational audit log entry."""

    id: int
    event_type: str
    title: str
    detail: str
    facility_id: str | None
    medicine_id: str | None
    created_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "event_type": self.event_type,
            "title": self.title,
            "detail": self.detail,
            "facility_id": self.facility_id,
            "medicine_id": self.medicine_id,
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class SimulationResult:
    """Complete deterministic output of the synthetic supply-chain simulation."""

    simulator_version: str
    catalog_version: str
    snapshot_date: date
    history_start_date: date
    history_end_date: date
    history_days: int
    seed: int
    facilities: list[dict[str, Any]]
    suppliers: list[dict[str, Any]]
    medicines: list[dict[str, Any]]
    inventory_batches: list[dict[str, Any]]
    daily_consumption: list[dict[str, Any]]
    stockout_events: list[dict[str, Any]]
    purchase_orders: list[dict[str, Any]]
    stock_transfers: list[dict[str, Any]]
    procurement_draft_items: list[dict[str, Any]]
    activity_logs: list[dict[str, Any]]
    ground_truth_df: pd.DataFrame
    initial_physical_stock_total: int

    def records_by_table(self) -> dict[str, list[dict[str, Any]]]:
        """Return operational table rows keyed by SQLite table name."""
        return {
            "facilities": self.facilities,
            "suppliers": self.suppliers,
            "medicines": self.medicines,
            "inventory_batches": self.inventory_batches,
            "daily_consumption": self.daily_consumption,
            "stockout_events": self.stockout_events,
            "purchase_orders": self.purchase_orders,
            "stock_transfers": self.stock_transfers,
            "procurement_draft_items": self.procurement_draft_items,
            "activity_logs": self.activity_logs,
        }

    def table_counts(self) -> dict[str, int]:
        """Return exact row counts for all 10 operational tables."""
        return {table: len(rows) for table, rows in self.records_by_table().items()}


def can_reserve_batch_for_transfer(
    batch: BatchRecord,
    *,
    quantity: int,
    expected_arrival_date: date,
    source_facility_id: str,
    target_facility_id: str,
    safety_margin_days: int = TRANSFER_SAFETY_MARGIN_DAYS,
) -> bool:
    """Return True only when batch meets every transfer eligibility and shelf-life rule."""
    if source_facility_id == target_facility_id:
        return False
    if quantity <= 0:
        return False
    if batch.facility_id != source_facility_id:
        return False
    if batch.status != "active":
        return False
    if batch.expiry_date <= expected_arrival_date + timedelta(days=safety_margin_days):
        return False
    return (batch.quantity_on_hand - batch.quantity_reserved) >= quantity


def outstanding_po_quantity(po: PurchaseOrderRecord) -> int:
    """Return genuinely outstanding PO units by status without double-counting partial deliveries."""
    if po.status in ("ordered", "in_transit", "delayed"):
        return max(0, po.quantity_ordered - (po.quantity_delivered or 0))
    return 0


def complete_transfer(
    *,
    transfer: StockTransferRecord,
    source_batch: BatchRecord,
    destination_batches: Sequence[BatchRecord],
    current_date: date,
    create_batch_fn: Callable[..., BatchRecord],
) -> BatchRecord:
    """Complete an in-transit transfer, refusing merges into quarantined or expired lots."""
    if transfer.status != "in_transit":
        raise ValueError(f"Transfer {transfer.id} is not in_transit (status={transfer.status})")
    if source_batch.expiry_date <= current_date:
        raise ValueError(
            f"Cannot complete transfer {transfer.id}: source batch {source_batch.batch_number} expired."
        )

    existing_dest = next(
        (
            b
            for b in destination_batches
            if b.facility_id == transfer.target_facility_id
            and b.medicine_id == transfer.medicine_id
            and b.batch_number == source_batch.batch_number
        ),
        None,
    )
    if existing_dest is not None:
        if existing_dest.status in ("quarantined", "expired"):
            raise ValueError(
                f"Refusing to merge transfer {transfer.id} into {existing_dest.status} "
                f"destination batch {existing_dest.batch_number}."
            )
        if existing_dest.expiry_date != source_batch.expiry_date:
            raise ValueError(
                f"Expiry date mismatch merging batch {existing_dest.batch_number}: "
                f"{existing_dest.expiry_date} != {source_batch.expiry_date}"
            )
        existing_dest.quantity_on_hand += transfer.quantity
        if existing_dest.status == "depleted" and existing_dest.expiry_date > current_date:
            existing_dest.status = "active"
        existing_dest.updated_at = _sim_ts(current_date, 11, 0)
        dest_batch = existing_dest
    else:
        dest_batch = create_batch_fn(
            facility_id=transfer.target_facility_id,
            medicine_id=transfer.medicine_id,
            batch_number=source_batch.batch_number,
            quantity_on_hand=transfer.quantity,
            expiry_date=source_batch.expiry_date,
            received_date=current_date,
            created_day=current_date,
        )

    transfer.destination_batch_id = dest_batch.id
    transfer.status = "completed"
    transfer.completed_at = _sim_ts(current_date, 11, 0)
    return dest_batch


def is_uncensored_observation(row: DailyConsumptionRecord) -> bool:
    """Conservative operational proxy: day had positive end-of-day usable stock."""
    return row.usable_closing_stock > 0


def estimate_operational_unmet_units(
    *,
    facility_id: str,
    medicine_id: str,
    start_date: date,
    end_date: date,
    daily_history: Sequence[DailyConsumptionRecord],
) -> int | None:
    """Estimate unmet units strictly from prior observable uncensored dispensing.

    Uses the 28-day pre-event window [start_date - 28, start_date - 1] filtered by
    `usable_closing_stock > 0`. Requires >= 3 eligible observations; otherwise returns None.
    """
    baseline_start = start_date - timedelta(days=28)
    baseline_rows = [
        r
        for r in daily_history
        if r.facility_id == facility_id
        and r.medicine_id == medicine_id
        and baseline_start <= r.date < start_date
        and is_uncensored_observation(r)
    ]
    if len(baseline_rows) < 3:
        return None

    baseline_rate = sum(r.units_dispensed for r in baseline_rows) / len(baseline_rows)
    rounded_rate = round(baseline_rate)

    episode_rows = [
        r
        for r in daily_history
        if r.facility_id == facility_id
        and r.medicine_id == medicine_id
        and start_date <= r.date <= end_date
    ]
    return sum(max(0, rounded_rate - r.units_dispensed) for r in episode_rows)


def attribute_stockout_cause(
    *,
    facility_id: str,
    medicine_id: str,
    event_date: date,
    daily_history: Sequence[DailyConsumptionRecord],
    batches: Sequence[BatchRecord],
    purchase_orders: Sequence[PurchaseOrderRecord],
    stock_transfers: Sequence[StockTransferRecord],
    procurement_drafts: Sequence[ProcurementDraftRecord],
    medicine: MedicineSpec,
    expected_lead_time_days: int,
    transit_days_from_depot: int,
    depot_id: str = "depot-01",
) -> tuple[str, str]:
    """Deterministically attribute an operational inventory-depletion cause as of event_date.

    Accepts operational records only (zero access to latent demand or ground truth)
    and enforces strict point-in-time observability with no future leakage.
    Priority order:
    1. expiry_writeoff (distinguishing expiry write-offs vs. batch quarantine)
    2. supplier_delay (point-in-time delayed status or recently delivered late PO)
    3. depot_shortage
    4. demand_spike
    5. under_order (grouped by request_group_id, ordered by (requested_at, min(id)))
    6. insufficient_evidence
    """
    # 1. Expiry write-off vs. Quarantine evidence within [event_date - 7, event_date]
    lookback_7 = event_date - timedelta(days=7)
    fac_med_recent = [
        r
        for r in daily_history
        if r.facility_id == facility_id
        and r.medicine_id == medicine_id
        and lookback_7 <= r.date <= event_date
    ]
    total_losses = sum(r.adjustment_losses for r in fac_med_recent)
    expired_batches = [
        b
        for b in batches
        if b.facility_id == facility_id
        and b.medicine_id == medicine_id
        and b.status == "expired"
        and lookback_7 <= b.expiry_date <= event_date
    ]
    if total_losses > 0 and expired_batches:
        batch_names = ", ".join(sorted(b.batch_number for b in expired_batches))
        return (
            "expiry_writeoff",
            f"Expiry write-off loss of {total_losses} units recorded for expired batch(es): {batch_names}.",
        )

    quarantined_batches = [
        b
        for b in batches
        if b.facility_id == facility_id
        and b.medicine_id == medicine_id
        and b.status == "quarantined"
        and b.quantity_on_hand > 0
        and b.quarantined_at is not None
        and lookback_7 <= b.quarantined_at <= event_date
    ]
    if quarantined_batches:
        q_units = sum(b.quantity_on_hand for b in quarantined_batches)
        q_names = ", ".join(sorted(b.batch_number for b in quarantined_batches))
        return (
            "expiry_writeoff",
            f"Batch quarantine removed {q_units} usable units across batch(es): {q_names}.",
        )

    # 2. Point-in-time Supplier Delay evidence (zero inspection of future actual_delivery_date)
    _ = expected_lead_time_days  # kept for signature stability across callers
    delayed_pos = [
        po
        for po in purchase_orders
        if po.medicine_id == medicine_id
        and po.ordered_date <= event_date
        and po.status != "cancelled"
        and (
            (po.status == "delayed" and po.expected_delivery_date < event_date)
            or (
                po.status == "delivered"
                and po.actual_delivery_date is not None
                and po.expected_delivery_date < po.actual_delivery_date <= event_date
                and po.actual_delivery_date >= lookback_7
            )
        )
    ]
    if delayed_pos:
        delayed_nums = ", ".join(sorted(po.order_number for po in delayed_pos))
        return (
            "supplier_delay",
            f"Upstream supplier purchase order(s) delayed past expected delivery: {delayed_nums}.",
        )

    # 3. Depot shortage evidence within [event_date - 5, event_date]
    lookback_5 = event_date - timedelta(days=5)
    depot_depleted_days = [
        r
        for r in daily_history
        if r.facility_id == depot_id
        and r.medicine_id == medicine_id
        and lookback_5 <= r.date <= event_date
        and r.usable_closing_stock == 0
    ]
    unfulfilled_recs = [
        tr
        for tr in stock_transfers
        if tr.target_facility_id == facility_id
        and tr.medicine_id == medicine_id
        and lookback_5 <= tr.requested_at.date() <= event_date
        and tr.status in ("recommended", "rejected")
    ]
    if depot_depleted_days or (
        unfulfilled_recs
        and any(
            r.usable_closing_stock == 0
            for r in daily_history
            if r.facility_id == depot_id
            and r.medicine_id == medicine_id
            and lookback_7 <= r.date <= event_date
        )
    ):
        return (
            "depot_shortage",
            f"District depot ({depot_id}) had zero usable stock during replenishment window.",
        )

    # 4. Observable demand_spike using conservative uncensored proxy (usable_closing_stock > 0)
    recent_start = event_date - timedelta(days=10)
    baseline_start = event_date - timedelta(days=38)
    baseline_end = event_date - timedelta(days=11)

    recent_uncensored = [
        r
        for r in daily_history
        if r.facility_id == facility_id
        and r.medicine_id == medicine_id
        and recent_start <= r.date < event_date
        and is_uncensored_observation(r)
    ]
    baseline_uncensored = [
        r
        for r in daily_history
        if r.facility_id == facility_id
        and r.medicine_id == medicine_id
        and baseline_start <= r.date <= baseline_end
        and is_uncensored_observation(r)
    ]
    if len(recent_uncensored) >= 3 and len(baseline_uncensored) >= 3:
        baseline_mean = sum(r.units_dispensed for r in baseline_uncensored) / len(baseline_uncensored)
        if baseline_mean > 0:
            recent_mean = sum(r.units_dispensed for r in recent_uncensored) / len(recent_uncensored)
            if recent_mean >= 1.45 * baseline_mean:
                ratio = recent_mean / baseline_mean
                return (
                    "demand_spike",
                    f"Observed uncensored dispensing rose {ratio:.2f}x ({recent_mean:.1f} vs {baseline_mean:.1f}/day).",
                )

    # 5. Documented observable under_order evidence within [event_date - 21, event_date]
    order_window_start = event_date - timedelta(days=21)
    under_drafts = [
        d
        for d in procurement_drafts
        if d.facility_id == facility_id
        and d.medicine_id == medicine_id
        and d.status == "submitted"
        and order_window_start <= d.updated_at.date() <= event_date
        and d.draft_units < d.recommended_units
    ]
    if under_drafts:
        latest = max(under_drafts, key=lambda d: (d.updated_at, d.id))
        return (
            "under_order",
            f"Submitted replenishment draft ordered {latest.draft_units} units below documented requirement {latest.recommended_units}.",
        )

    # Group split-batch transfers by explicit request_group_id and pick latest by (requested_at, min(id))
    candidate_transfers = [
        tr
        for tr in stock_transfers
        if tr.target_facility_id == facility_id
        and tr.medicine_id == medicine_id
        and tr.status in ("completed", "in_transit", "authorised")
        and order_window_start <= tr.requested_at.date() <= event_date
    ]
    if candidate_transfers:
        groups: dict[str, list[StockTransferRecord]] = {}
        for tr in candidate_transfers:
            g_id = tr.request_group_id if tr.request_group_id is not None else f"__single_{tr.id}"
            groups.setdefault(g_id, []).append(tr)

        latest_group_id, latest_group = max(
            groups.items(),
            key=lambda item: (
                max(t.requested_at for t in item[1]),
                min(t.id for t in item[1]),
            ),
        )
        latest_req_at = max(t.requested_at for t in latest_group)
        latest_min_id = min(t.id for t in latest_group)
        req_date = latest_req_at.date()
        grouped_qty = sum(t.quantity for t in latest_group)

        req_baseline = [
            r
            for r in daily_history
            if r.facility_id == facility_id
            and r.medicine_id == medicine_id
            and (req_date - timedelta(days=28)) <= r.date < req_date
            and is_uncensored_observation(r)
        ]
        if len(req_baseline) >= 3:
            avg_daily = sum(r.units_dispensed for r in req_baseline) / len(req_baseline)
            if avg_daily > 0:
                usable_at_req = next(
                    (
                        r.usable_closing_stock
                        for r in daily_history
                        if r.facility_id == facility_id
                        and r.medicine_id == medicine_id
                        and r.date == req_date - timedelta(days=1)
                    ),
                    0,
                )
                other_in_transit_at_req = sum(
                    t.quantity
                    for t in stock_transfers
                    if t.target_facility_id == facility_id
                    and t.medicine_id == medicine_id
                    and (t.request_group_id if t.request_group_id is not None else f"__single_{t.id}")
                    != latest_group_id
                    and (
                        t.requested_at < latest_req_at
                        or (t.requested_at == latest_req_at and t.id < latest_min_id)
                    )
                    and t.status in ("authorised", "in_transit", "completed")
                    and (t.completed_at is None or t.completed_at.date() >= req_date)
                )
                observable_req = max(
                    1,
                    math.ceil(
                        avg_daily * (medicine.target_coverage_days + transit_days_from_depot)
                        - usable_at_req
                        - other_in_transit_at_req
                    ),
                )
                if grouped_qty < observable_req:
                    return (
                        "under_order",
                        f"Replenishment request ({latest_group_id}) of {grouped_qty} units fell below observable requirement {observable_req}.",
                    )

    # 6. Insufficient operational evidence
    return (
        "insufficient_evidence",
        "Insufficient observable operational evidence to establish a single root cause.",
    )


def build_snapshot_procurement_drafts(
    *,
    reference_date: date,
    facilities: Sequence[FacilitySpec],
    medicines: Sequence[MedicineSpec],
    suppliers_by_id: Mapping[str, SupplierSpec],
    batches: Sequence[BatchRecord],
    daily_by_key: Mapping[tuple[str, str], Sequence[DailyConsumptionRecord]],
    stock_transfers: Sequence[StockTransferRecord],
    purchase_orders: Sequence[PurchaseOrderRecord],
    existing_drafts: Sequence[ProcurementDraftRecord],
    start_draft_id: int,
    max_drafts: int = 2,
    depot_id: str = "depot-01",
    safety_margin_days: int = TRANSFER_SAFETY_MARGIN_DAYS,
) -> list[ProcurementDraftRecord]:
    """Derive snapshot procurement/redistribution drafts using two-stage earmarking.

    Stage 1 calculates eligible at-risk (phc, medicine) candidates from uncensored
    28-day demand, net position (usable + incoming transfers + outstanding POs), and
    safety-buffer coverage without touching depot capacity.
    Stage 2 ranks candidates deterministically, selects the top `max_drafts`, and
    allocates/earmarks depot stock strictly across those selected recommendations.
    """
    window_start = reference_date - timedelta(days=27)
    active_draft_keys = {
        (d.facility_id, d.medicine_id) for d in existing_drafts if d.status == "draft"
    }

    # Pre-index incoming transfers and outstanding POs per (facility_id, medicine_id)
    incoming_transfers_map: dict[tuple[str, str], int] = {}
    for tr in stock_transfers:
        if tr.status in ("authorised", "in_transit"):
            k = (tr.target_facility_id, tr.medicine_id)
            incoming_transfers_map[k] = incoming_transfers_map.get(k, 0) + tr.quantity

    incoming_pos_map: dict[tuple[str, str], int] = {}
    for po in purchase_orders:
        out_qty = outstanding_po_quantity(po)
        if out_qty > 0:
            k = (po.facility_id, po.medicine_id)
            incoming_pos_map[k] = incoming_pos_map.get(k, 0) + out_qty

    usable_map: dict[tuple[str, str], int] = {}
    for b in batches:
        u = b.usable_quantity(reference_date)
        if u > 0:
            k = (b.facility_id, b.medicine_id)
            usable_map[k] = usable_map.get(k, 0) + u

    # Stage 1: Score and rank eligible candidates (read-only, zero depot earmarking)
    # tuple: (coverage_days, fac_id, med_id, fac_spec, med_spec, avg_daily, net_position)
    candidates: list[tuple[float, str, str, FacilitySpec, MedicineSpec, float, int]] = []
    for fac in facilities:
        if fac.facility_type != "phc":
            continue
        for med in medicines:
            key = (fac.id, med.id)
            if key in active_draft_keys:
                continue

            series_rows = daily_by_key.get(key, ())
            uncensored_window = [
                r
                for r in series_rows
                if window_start <= r.date <= reference_date and is_uncensored_observation(r)
            ]
            if len(uncensored_window) < 3:
                continue

            avg_daily = sum(r.units_dispensed for r in uncensored_window) / len(uncensored_window)
            if avg_daily <= 0:
                continue

            net_pos = (
                usable_map.get(key, 0)
                + incoming_transfers_map.get(key, 0)
                + incoming_pos_map.get(key, 0)
            )
            coverage_days = net_pos / avg_daily
            if coverage_days >= med.safety_buffer_days:
                continue

            sup = suppliers_by_id[med.preferred_supplier_id]
            q_red = max(
                0,
                math.ceil(avg_daily * (med.target_coverage_days + fac.transit_days_from_depot))
                - net_pos,
            )
            q_po = max(
                0,
                math.ceil(
                    avg_daily
                    * (med.target_coverage_days + sup.expected_lead_time_days + fac.transit_days_from_depot)
                )
                - net_pos,
            )
            if q_red <= 0 and q_po <= 0:
                continue

            candidates.append((coverage_days, fac.id, med.id, fac, med, avg_daily, net_pos))

    candidates.sort(key=lambda item: (item[0], item[1], item[2]))
    selected = candidates[:max_drafts]

    # Stage 2: Earmark depot capacity ONLY across the final selected recommendations
    depot_batches_by_med: dict[str, list[BatchRecord]] = {}
    for b in batches:
        if b.facility_id == depot_id and b.is_usable_on(reference_date):
            depot_batches_by_med.setdefault(b.medicine_id, []).append(b)

    earmarked_depot: dict[str, int] = {}
    drafts: list[ProcurementDraftRecord] = []
    next_id = start_draft_id

    for _cov, fac_id, med_id, fac, med, avg_daily, net_pos in selected:
        min_expiry = reference_date + timedelta(days=fac.transit_days_from_depot + safety_margin_days)
        depot_eligible_raw = sum(
            max(0, b.quantity_on_hand - b.quantity_reserved)
            for b in depot_batches_by_med.get(med_id, ())
            if b.expiry_date > min_expiry
        )
        depot_available = max(0, depot_eligible_raw - earmarked_depot.get(med_id, 0))

        q_red = max(
            0,
            math.ceil(avg_daily * (med.target_coverage_days + fac.transit_days_from_depot)) - net_pos,
        )
        if q_red > 0 and depot_available >= q_red:
            rec_units = min(999_999, q_red)
            earmarked_depot[med_id] = earmarked_depot.get(med_id, 0) + rec_units
            drafts.append(
                ProcurementDraftRecord(
                    id=next_id,
                    facility_id=fac_id,
                    medicine_id=med_id,
                    source_facility_id=depot_id,
                    action_type="redistribution",
                    recommended_units=rec_units,
                    draft_units=rec_units,
                    status="draft",
                    updated_at=_sim_ts(reference_date, 17, 0),
                )
            )
            next_id += 1
        else:
            sup = suppliers_by_id[med.preferred_supplier_id]
            q_po = max(
                0,
                math.ceil(
                    avg_daily
                    * (med.target_coverage_days + sup.expected_lead_time_days + fac.transit_days_from_depot)
                )
                - net_pos,
            )
            if q_po > 0:
                rec_units = min(999_999, q_po)
                drafts.append(
                    ProcurementDraftRecord(
                        id=next_id,
                        facility_id=fac_id,
                        medicine_id=med_id,
                        source_facility_id=None,
                        action_type="purchase",
                        recommended_units=rec_units,
                        draft_units=rec_units,
                        status="draft",
                        updated_at=_sim_ts(reference_date, 17, 0),
                    )
                )
                next_id += 1

    return drafts


def _generate_latent_demand_matrix(
    *,
    dates: list[date],
    seed: int,
    latent_demand_overrides: Mapping[tuple[str, str, int], int] | None = None,
) -> dict[tuple[str, str, int], int]:
    """Generate integer PHC daily latent demand via Gamma-Poisson mixture."""
    rng = np.random.default_rng(seed)
    matrix: dict[tuple[str, str, int], int] = {}

    spike_lookup: dict[tuple[str, str], list[tuple[int, int, float]]] = {}
    for w in DEMAND_SPIKE_WINDOWS:
        spike_lookup.setdefault((w.facility_id, w.medicine_id), []).append(
            (w.start_day_idx, w.end_day_idx, w.multiplier)
        )

    for fac in FACILITIES:
        if fac.facility_type != "phc":
            continue
        for med in MEDICINES:
            fac_med_mult = fac.medicine_multipliers.get(med.id, 1.0)
            base_rate = med.network_daily_base * fac.demand_share * fac_med_mult
            k = med.dispersion_k

            for day_idx, current_date in enumerate(dates):
                dow_weight = fac.weekday_weights[current_date.weekday()]
                season_angle = 2.0 * math.pi * ((day_idx - med.season_phase_days) / 365.0)
                season_factor = 1.0 + med.season_amplitude * math.sin(season_angle)

                spike_mult = 1.0
                for s_start, s_end, mult in spike_lookup.get((fac.id, med.id), ()):
                    if s_start <= day_idx <= s_end:
                        spike_mult *= mult

                mean_lambda = max(0.05, base_rate * dow_weight * season_factor * spike_mult)
                gamma_rate = rng.gamma(shape=k, scale=mean_lambda / k)
                sampled = int(rng.poisson(lam=gamma_rate))
                matrix[(fac.id, med.id, day_idx)] = sampled

    if latent_demand_overrides:
        for key, value in latent_demand_overrides.items():
            if value < 0:
                raise ValueError("Latent demand override cannot be negative")
            matrix[key] = int(value)

    return matrix


def run_simulation(
    *,
    snapshot_date: date = date(2026, 6, 26),
    history_days: int = 450,
    seed: int = 42,
    latent_demand_overrides: Mapping[tuple[str, str, int], int] | None = None,
    po_delay_overrides: Mapping[tuple[str, int], int] | None = None,
) -> SimulationResult:
    """Run the pure deterministic 450-day two-echelon healthcare supply simulation."""
    if history_days < 30:
        raise ValueError("history_days must be at least 30")

    start_date = snapshot_date - timedelta(days=history_days - 1)
    dates = [start_date + timedelta(days=i) for i in range(history_days)]
    rng = np.random.default_rng(seed + 1000)

    latent_matrix = _generate_latent_demand_matrix(
        dates=dates,
        seed=seed,
        latent_demand_overrides=latent_demand_overrides,
    )

    suppliers_by_id = {s.id: s for s in SUPPLIERS}

    # Static master tables
    facilities_rows = [
        {
            "id": f.id,
            "code": f.code,
            "name": f.name,
            "facility_type": f.facility_type,
            "parent_facility_id": f.parent_facility_id,
            "region": f.region,
            "is_active": True,
            "created_at": _sim_ts(start_date - timedelta(days=30), 8, 0),
        }
        for f in FACILITIES
    ]
    suppliers_rows = [
        {
            "id": s.id,
            "code": s.code,
            "name": s.name,
            "region": s.region,
            "expected_lead_time_days": s.expected_lead_time_days,
            "lead_time_std_days": s.lead_time_std_days,
            "is_active": True,
            "created_at": _sim_ts(start_date - timedelta(days=30), 8, 0),
        }
        for s in SUPPLIERS
    ]
    medicines_rows = [
        {
            "id": m.id,
            "name": m.name,
            "category": m.category,
            "unit": m.unit,
            "preferred_supplier_id": m.preferred_supplier_id,
            "safety_buffer_days": m.safety_buffer_days,
            "target_coverage_days": m.target_coverage_days,
            "expiry_alert_days": m.expiry_alert_days,
            "is_essential": True,
            "created_at": _sim_ts(start_date - timedelta(days=30), 8, 0),
        }
        for m in MEDICINES
    ]

    # Mutable indexed simulation state
    batches: list[BatchRecord] = []
    batch_by_id: dict[int, BatchRecord] = {}
    batches_by_key: dict[tuple[str, str], list[BatchRecord]] = {
        (f.id, m.id): [] for f in FACILITIES for m in MEDICINES
    }
    daily_records: list[DailyConsumptionRecord] = []
    daily_by_key: dict[tuple[str, str], list[DailyConsumptionRecord]] = {
        (f.id, m.id): [] for f in FACILITIES for m in MEDICINES
    }
    purchase_orders: list[PurchaseOrderRecord] = []
    stock_transfers: list[StockTransferRecord] = []
    stockout_events: list[StockoutEventRecord] = []
    procurement_drafts: list[ProcurementDraftRecord] = []
    activity_logs: list[ActivityLogRecord] = []
    ground_truth_rows: list[dict[str, Any]] = []

    next_batch_id = 1
    next_daily_id = 1
    next_po_id = 1
    next_transfer_id = 1
    next_req_seq = 1
    next_stockout_id = 1
    next_draft_id = 1
    next_activity_id = 1

    def add_batch(
        *,
        facility_id: str,
        medicine_id: str,
        batch_number: str,
        quantity_on_hand: int,
        expiry_date: date,
        received_date: date,
        created_day: date,
        status: str = "active",
    ) -> BatchRecord:
        nonlocal next_batch_id
        rec = BatchRecord(
            id=next_batch_id,
            facility_id=facility_id,
            medicine_id=medicine_id,
            batch_number=batch_number,
            quantity_on_hand=quantity_on_hand,
            quantity_reserved=0,
            expiry_date=expiry_date,
            received_date=received_date,
            status=status,
            quarantined_at=None,
            reviewed_at=None,
            created_at=_sim_ts(created_day, 9, 0),
            updated_at=_sim_ts(created_day, 9, 0),
        )
        next_batch_id += 1
        batches.append(rec)
        batch_by_id[rec.id] = rec
        batches_by_key[(facility_id, medicine_id)].append(rec)
        return rec

    def log_activity(
        *,
        day: date,
        event_type: str,
        title: str,
        detail: str,
        facility_id: str | None = None,
        medicine_id: str | None = None,
        hour: int = 16,
    ) -> None:
        nonlocal next_activity_id
        activity_logs.append(
            ActivityLogRecord(
                id=next_activity_id,
                event_type=event_type,
                title=title,
                detail=detail,
                facility_id=facility_id,
                medicine_id=medicine_id,
                created_at=_sim_ts(day, hour, 0),
            )
        )
        next_activity_id += 1

    def record_delivered_scenario_po(
        *,
        facility_id: str,
        medicine: MedicineSpec,
        batch: BatchRecord,
        delivery_date: date,
        quantity: int,
    ) -> None:
        nonlocal next_po_id
        sup = _supplier_by_id(medicine.preferred_supplier_id)
        ordered_d = max(start_date - timedelta(days=30), delivery_date - timedelta(days=sup.expected_lead_time_days))
        purchase_orders.append(
            PurchaseOrderRecord(
                id=next_po_id,
                order_number=f"PO-{delivery_date.strftime('%y%m%d')}-{next_po_id:04d}",
                facility_id=facility_id,
                medicine_id=medicine.id,
                supplier_id=sup.id,
                received_batch_id=batch.id,
                ordered_date=ordered_d,
                expected_delivery_date=delivery_date,
                actual_delivery_date=delivery_date,
                quantity_ordered=quantity,
                quantity_delivered=quantity,
                status="delivered",
                created_at=_sim_ts(ordered_d, 15, 0),
                scheduled_delivery_date=delivery_date,
            )
        )
        next_po_id += 1

    # ------------------------------------------------------------------
    # Initial Inventory Allocation (Pre-Day 1 across all 30 series)
    # ------------------------------------------------------------------
    initial_stock_total = 0
    for med in MEDICINES:
        depot_total = max(280, round(med.network_daily_base * 32))
        lot1_qty = depot_total // 2
        lot2_qty = depot_total - lot1_qty

        b1 = add_batch(
            facility_id="depot-01",
            medicine_id=med.id,
            batch_number=f"{med.id.upper()}-INIT-D01-1",
            quantity_on_hand=lot1_qty,
            expiry_date=start_date + timedelta(days=max(120, med.shelf_life_days - 40)),
            received_date=start_date - timedelta(days=18),
            created_day=start_date - timedelta(days=18),
        )
        b2 = add_batch(
            facility_id="depot-01",
            medicine_id=med.id,
            batch_number=f"{med.id.upper()}-INIT-D01-2",
            quantity_on_hand=lot2_qty,
            expiry_date=start_date + timedelta(days=med.shelf_life_days - 10),
            received_date=start_date - timedelta(days=5),
            created_day=start_date - timedelta(days=5),
        )
        initial_stock_total += b1.quantity_on_hand + b2.quantity_on_hand

        for fac in FACILITIES:
            if fac.facility_type != "phc":
                continue
            fac_mult = fac.medicine_multipliers.get(med.id, 1.0)
            phc_daily = med.network_daily_base * fac.demand_share * fac_mult
            init_qty = max(25, round(phc_daily * 16))
            b_phc = add_batch(
                facility_id=fac.id,
                medicine_id=med.id,
                batch_number=f"{med.id.upper()}-INIT-{fac.code}",
                quantity_on_hand=init_qty,
                expiry_date=start_date + timedelta(days=med.shelf_life_days - 15),
                received_date=start_date - timedelta(days=10),
                created_day=start_date - timedelta(days=10),
            )
            initial_stock_total += b_phc.quantity_on_hand

    expiry_by_day: dict[int, list[Any]] = {}
    for esc in EXPIRY_SCENARIOS:
        expiry_by_day.setdefault(esc.trigger_day_idx, []).append(esc)

    delay_by_day: dict[tuple[str, int], Any] = {
        (dw.medicine_id, dw.trigger_day_idx): dw for dw in SUPPLIER_DELAY_WINDOWS
    }
    under_order_by_day: dict[tuple[str, str, int], Any] = {
        (uw.facility_id, uw.medicine_id, uw.trigger_day_idx): uw for uw in UNDER_ORDER_WINDOWS
    }

    # Stores (start_date, open_cause, open_notes) captured at episode opening
    open_stockout_state: dict[tuple[str, str], tuple[date, str, str] | None] = {
        (f.id, m.id): None for f in FACILITIES if f.facility_type == "phc" for m in MEDICINES
    }

    def is_spike_suppressed(facility_id: str, medicine_id: str, day_idx: int) -> bool:
        for w in DEMAND_SPIKE_WINDOWS:
            if (
                w.facility_id == facility_id
                and w.medicine_id == medicine_id
                and w.suppress_replenish_from_day <= day_idx <= w.end_day_idx
            ):
                return True
        return False

    def is_depot_po_halted(medicine_id: str, day_idx: int) -> bool:
        for dw in DEPOT_SHORTAGE_WINDOWS:
            if dw.medicine_id == medicine_id and dw.halt_po_start_day <= day_idx < dw.halt_po_end_day:
                return True
        return False

    def is_expiry_replenish_paused(facility_id: str, medicine_id: str, day_idx: int) -> bool:
        for esc in EXPIRY_SCENARIOS:
            if (
                esc.causes_depletion
                and esc.facility_id == facility_id
                and esc.medicine_id == medicine_id
                and (esc.trigger_day_idx - 22) <= day_idx <= (esc.trigger_day_idx + 5)
            ):
                return True
        return False

    def is_under_order_cooldown(facility_id: str, medicine_id: str, day_idx: int) -> bool:
        for uw in UNDER_ORDER_WINDOWS:
            if (
                uw.facility_id == facility_id
                and uw.medicine_id == medicine_id
                and (
                    (uw.trigger_day_idx - 10) <= day_idx < uw.trigger_day_idx
                    or uw.trigger_day_idx < day_idx <= (uw.trigger_day_idx + 14)
                )
            ):
                return True
        return False

    def batch_usable_total(facility_id: str, medicine_id: str, day: date) -> int:
        return sum(b.usable_quantity(day) for b in batches_by_key[(facility_id, medicine_id)])

    def batch_physical_total(facility_id: str, medicine_id: str) -> int:
        return sum(b.quantity_on_hand for b in batches_by_key[(facility_id, medicine_id)])

    def active_in_transit_to(facility_id: str, medicine_id: str) -> int:
        return sum(
            tr.quantity
            for tr in stock_transfers
            if tr.target_facility_id == facility_id
            and tr.medicine_id == medicine_id
            and tr.status in ("authorised", "in_transit")
        )

    def open_po_qty_for(medicine_id: str) -> int:
        return sum(
            outstanding_po_quantity(po)
            for po in purchase_orders
            if po.facility_id == "depot-01" and po.medicine_id == medicine_id
        )

    def place_po(
        *,
        medicine: MedicineSpec,
        day: date,
        day_idx: int,
        quantity_ordered: int,
        delay_days: int = 0,
        force_open_past_snapshot: bool = False,
    ) -> PurchaseOrderRecord:
        nonlocal next_po_id
        sup = _supplier_by_id(medicine.preferred_supplier_id)
        expected_lt = sup.expected_lead_time_days
        expected_date = day + timedelta(days=expected_lt)

        effective_delay = (
            po_delay_overrides[(medicine.id, day_idx)]
            if po_delay_overrides and (medicine.id, day_idx) in po_delay_overrides
            else delay_days
        )
        if effective_delay > 0:
            scheduled_date = expected_date + timedelta(days=effective_delay)
        else:
            jitter = int(round(float(rng.normal(0.0, sup.lead_time_std_days * 0.35))))
            actual_lt = max(1, expected_lt + jitter)
            scheduled_date = day + timedelta(days=actual_lt)

        if force_open_past_snapshot and scheduled_date <= snapshot_date:
            scheduled_date = snapshot_date + timedelta(days=4)

        po = PurchaseOrderRecord(
            id=next_po_id,
            order_number=f"PO-{day.strftime('%y%m%d')}-{next_po_id:04d}",
            facility_id="depot-01",
            medicine_id=medicine.id,
            supplier_id=sup.id,
            received_batch_id=None,
            ordered_date=day,
            expected_delivery_date=expected_date,
            actual_delivery_date=None,
            quantity_ordered=quantity_ordered,
            quantity_delivered=None,
            status="in_transit" if day_idx < history_days - 1 else "ordered",
            created_at=_sim_ts(day, 15, 0),
            scheduled_delivery_date=scheduled_date,
        )
        next_po_id += 1
        purchase_orders.append(po)
        return po

    def find_eligible_depot_batches(
        *,
        medicine_id: str,
        quantity: int,
        expected_arrival_date: date,
        day: date,
    ) -> list[tuple[BatchRecord, int]]:
        """Allocate up to quantity across eligible depot batches in FEFO order."""
        candidates = [
            b
            for b in batches_by_key[("depot-01", medicine_id)]
            if b.is_usable_on(day)
            and b.expiry_date > expected_arrival_date + timedelta(days=TRANSFER_SAFETY_MARGIN_DAYS)
            and (b.quantity_on_hand - b.quantity_reserved) > 0
        ]
        candidates.sort(key=lambda b: (b.expiry_date, b.received_date, b.id))
        allocations: list[tuple[BatchRecord, int]] = []
        remaining = quantity
        for b in candidates:
            if remaining <= 0:
                break
            avail = b.quantity_on_hand - b.quantity_reserved
            take = min(avail, remaining)
            if take > 0:
                allocations.append((b, take))
                remaining -= take
        return allocations

    # ------------------------------------------------------------------
    # Main 450-Day Simulation Loop
    # ------------------------------------------------------------------
    for day_idx, current_date in enumerate(dates):
        opening_map: dict[tuple[str, str], int] = {
            (f.id, m.id): batch_physical_total(f.id, m.id)
            for f in FACILITIES
            for m in MEDICINES
        }
        receipts_map = {(f.id, m.id): 0 for f in FACILITIES for m in MEDICINES}
        transfers_in_map = {(f.id, m.id): 0 for f in FACILITIES for m in MEDICINES}
        gains_map = {(f.id, m.id): 0 for f in FACILITIES for m in MEDICINES}
        dispensed_map = {(f.id, m.id): 0 for f in FACILITIES for m in MEDICINES}
        transfers_out_map = {(f.id, m.id): 0 for f in FACILITIES for m in MEDICINES}
        losses_map = {(f.id, m.id): 0 for f in FACILITIES for m in MEDICINES}

        # Inject scheduled short-dated expiry batch or quarantine lot backed by delivered POs
        for esc in EXPIRY_SCENARIOS:
            prep_day = esc.trigger_day_idx - 20
            if esc.kind == "expiry_writeoff" and day_idx == prep_day:
                med = _medicine_by_id(esc.medicine_id)
                lot_num = f"{esc.medicine_id.upper()}-{esc.batch_suffix}"
                b_short = add_batch(
                    facility_id=esc.facility_id,
                    medicine_id=esc.medicine_id,
                    batch_number=lot_num,
                    quantity_on_hand=esc.quantity,
                    expiry_date=dates[esc.trigger_day_idx],
                    received_date=current_date,
                    created_day=current_date,
                )
                record_delivered_scenario_po(
                    facility_id=esc.facility_id,
                    medicine=med,
                    batch=b_short,
                    delivery_date=current_date,
                    quantity=esc.quantity,
                )
                receipts_map[(esc.facility_id, esc.medicine_id)] += esc.quantity
                log_activity(
                    day=current_date,
                    event_type="stock_received",
                    title="Short-dated batch received",
                    detail=f"{esc.quantity} units · {b_short.batch_number}",
                    facility_id=esc.facility_id,
                    medicine_id=esc.medicine_id,
                    hour=9,
                )
            if esc.kind == "quarantine" and day_idx == prep_day:
                med = _medicine_by_id(esc.medicine_id)
                lot_num = f"{esc.medicine_id.upper()}-{esc.batch_suffix}"
                b_q_prep = add_batch(
                    facility_id=esc.facility_id,
                    medicine_id=esc.medicine_id,
                    batch_number=lot_num,
                    quantity_on_hand=esc.quantity,
                    expiry_date=current_date + timedelta(days=390),
                    received_date=current_date,
                    created_day=current_date,
                )
                record_delivered_scenario_po(
                    facility_id=esc.facility_id,
                    medicine=med,
                    batch=b_q_prep,
                    delivery_date=current_date,
                    quantity=esc.quantity,
                )
                receipts_map[(esc.facility_id, esc.medicine_id)] += esc.quantity
                log_activity(
                    day=current_date,
                    event_type="stock_received",
                    title="Batch received",
                    detail=f"{esc.quantity} units · {b_q_prep.batch_number}",
                    facility_id=esc.facility_id,
                    medicine_id=esc.medicine_id,
                    hour=9,
                )

        # 2a. Pre-dispatch expiry/shelf-life verification for authorised transfers
        for tr in stock_transfers:
            if tr.status != "authorised" or tr.source_batch_id is None:
                continue
            src_batch = batch_by_id[tr.source_batch_id]
            expected_arr = tr.scheduled_arrival_date or (
                current_date + timedelta(days=_facility_by_id(tr.target_facility_id).transit_days_from_depot)
            )
            if (
                src_batch.status != "active"
                or src_batch.expiry_date <= expected_arr + timedelta(days=TRANSFER_SAFETY_MARGIN_DAYS)
            ):
                src_batch.quantity_reserved -= tr.quantity
                src_batch.updated_at = _sim_ts(current_date, 8, 30)
                tr.status = "rejected"
                log_activity(
                    day=current_date,
                    event_type="transfer_rejected",
                    title="Authorised transfer rejected",
                    detail=f"{tr.quantity} units · {src_batch.batch_number} inside expiry safety margin",
                    facility_id=tr.source_facility_id,
                    medicine_id=tr.medicine_id,
                    hour=8,
                )

        # 2b. Expiry write-offs (batches expiring on or before current_date)
        for batch in batches:
            if batch.status == "active" and batch.expiry_date <= current_date:
                if batch.quantity_on_hand > 0:
                    lost = batch.quantity_on_hand
                    losses_map[(batch.facility_id, batch.medicine_id)] += lost
                    batch.quantity_on_hand = 0
                    batch.quantity_reserved = 0
                    batch.status = "expired"
                    batch.updated_at = _sim_ts(current_date, 9, 15)
                    log_activity(
                        day=current_date,
                        event_type="expiry_writeoff",
                        title="Expired batch written off",
                        detail=f"{lost} units · {batch.batch_number}",
                        facility_id=batch.facility_id,
                        medicine_id=batch.medicine_id,
                        hour=9,
                    )
                else:
                    batch.status = "expired"
                    batch.updated_at = _sim_ts(current_date, 9, 15)

        # 2c. Scheduled quarantine events and cycle-count audit gain
        for esc in expiry_by_day.get(day_idx, ()):
            if esc.kind == "quarantine":
                target_lot = f"{esc.medicine_id.upper()}-{esc.batch_suffix}"
                for b in batches_by_key[(esc.facility_id, esc.medicine_id)]:
                    if b.batch_number == target_lot and b.status == "active" and b.quantity_on_hand > 0:
                        b.status = "quarantined"
                        b.quarantined_at = current_date
                        b.updated_at = _sim_ts(current_date, 9, 30)
                        log_activity(
                            day=current_date,
                            event_type="batch_quarantined",
                            title="Batch placed in quarantine",
                            detail=f"{b.quantity_on_hand} units · {b.batch_number}",
                            facility_id=esc.facility_id,
                            medicine_id=esc.medicine_id,
                            hour=9,
                        )

        if day_idx == 140:
            ato_batches = [
                b for b in batches_by_key[("phc-01", "ato")] if b.is_usable_on(current_date)
            ]
            if ato_batches:
                ato_batches[0].quantity_on_hand += 15
                ato_batches[0].updated_at = _sim_ts(current_date, 9, 45)
                gains_map[("phc-01", "ato")] += 15
                log_activity(
                    day=current_date,
                    event_type="audit_gain",
                    title="Cycle count reconciled",
                    detail=f"+15 units · {ato_batches[0].batch_number}",
                    facility_id="phc-01",
                    medicine_id="ato",
                    hour=9,
                )

        # 3. Receive inbound supplier Purchase Orders at depot-01 (point-in-time delivery)
        for po in purchase_orders:
            if po.status in ("ordered", "in_transit", "delayed"):
                if po.scheduled_delivery_date == current_date:
                    med = _medicine_by_id(po.medicine_id)
                    shelf_days = med.shelf_life_days
                    if med.id == "ins" and (snapshot_date - current_date).days < 130:
                        exp_date = date(2026, 7, 28)
                    elif med.id == "sal" and (snapshot_date - current_date).days < 240:
                        exp_date = date(2026, 9, 2)
                    else:
                        exp_date = current_date + timedelta(days=shelf_days)

                    lot_code = f"{med.id.upper()}-{current_date.strftime('%y%m%d')}-{po.id:03d}"
                    new_b = add_batch(
                        facility_id=po.facility_id,
                        medicine_id=po.medicine_id,
                        batch_number=lot_code,
                        quantity_on_hand=po.quantity_ordered,
                        expiry_date=exp_date,
                        received_date=current_date,
                        created_day=current_date,
                    )
                    po.status = "delivered"
                    po.actual_delivery_date = current_date
                    po.quantity_delivered = po.quantity_ordered
                    po.received_batch_id = new_b.id
                    receipts_map[(po.facility_id, po.medicine_id)] += po.quantity_ordered
                    log_activity(
                        day=current_date,
                        event_type="po_delivered",
                        title="Supplier delivery received",
                        detail=f"{po.quantity_ordered} units · {med.name} ({lot_code})",
                        facility_id=po.facility_id,
                        medicine_id=po.medicine_id,
                        hour=10,
                    )
                elif po.expected_delivery_date < current_date and po.status != "delayed":
                    po.status = "delayed"

        # 4. Complete inbound StockTransfers arriving on current_date (guarding against quarantined/expired)
        for tr in stock_transfers:
            if tr.status == "in_transit" and tr.scheduled_arrival_date == current_date:
                assert tr.source_batch_id is not None
                src_batch = batch_by_id[tr.source_batch_id]
                complete_transfer(
                    transfer=tr,
                    source_batch=src_batch,
                    destination_batches=batches_by_key[(tr.target_facility_id, tr.medicine_id)],
                    current_date=current_date,
                    create_batch_fn=add_batch,
                )
                transfers_in_map[(tr.target_facility_id, tr.medicine_id)] += tr.quantity

        # 5. PHC patient dispensing (FEFO) and isolated ground-truth logging
        for fac in FACILITIES:
            if fac.facility_type != "phc":
                continue
            for med in MEDICINES:
                latent_demand = latent_matrix[(fac.id, med.id, day_idx)]
                usable_before = batch_usable_total(fac.id, med.id, current_date)
                dispensed = min(latent_demand, usable_before)

                remaining = dispensed
                eligible_batches = sorted(
                    [
                        b
                        for b in batches_by_key[(fac.id, med.id)]
                        if b.usable_quantity(current_date) > 0
                    ],
                    key=lambda b: (b.expiry_date, b.received_date, b.id),
                )
                for b in eligible_batches:
                    if remaining <= 0:
                        break
                    avail = b.usable_quantity(current_date)
                    take = min(avail, remaining)
                    b.quantity_on_hand -= take
                    if b.quantity_on_hand == 0 and b.quantity_reserved == 0:
                        b.status = "depleted"
                    b.updated_at = _sim_ts(current_date, 13, 0)
                    remaining -= take
                assert remaining == 0

                dispensed_map[(fac.id, med.id)] = dispensed
                unmet_actual = max(0, latent_demand - dispensed)
                ground_truth_rows.append(
                    {
                        "facility_id": fac.id,
                        "medicine_id": med.id,
                        "date": current_date.isoformat(),
                        "facility_type": fac.facility_type,
                        "latent_true_demand": latent_demand,
                        "was_stockout": latent_demand > dispensed,
                        "simulated_unmet_units": unmet_actual,
                    }
                )

        # 6a. Dispatch authorised transfers scheduled for current_date
        for tr in stock_transfers:
            if tr.status == "authorised" and tr.scheduled_dispatch_date == current_date:
                assert tr.source_batch_id is not None
                src_batch = batch_by_id[tr.source_batch_id]
                transit_days = _facility_by_id(tr.target_facility_id).transit_days_from_depot
                expected_arr = tr.scheduled_arrival_date or (current_date + timedelta(days=transit_days))
                if not (
                    src_batch.status == "active"
                    and src_batch.expiry_date > expected_arr + timedelta(days=TRANSFER_SAFETY_MARGIN_DAYS)
                    and src_batch.quantity_reserved >= tr.quantity
                    and src_batch.quantity_on_hand >= tr.quantity
                ):
                    src_batch.quantity_reserved -= tr.quantity
                    tr.status = "rejected"
                    continue

                src_batch.quantity_on_hand -= tr.quantity
                src_batch.quantity_reserved -= tr.quantity
                if src_batch.quantity_on_hand == 0 and src_batch.quantity_reserved == 0:
                    src_batch.status = "depleted"
                src_batch.updated_at = _sim_ts(current_date, 14, 0)

                tr.status = "in_transit"
                tr.dispatched_at = _sim_ts(current_date, 14, 0)
                transfers_out_map[(tr.source_facility_id, tr.medicine_id)] += tr.quantity

        # 6b. Trigger deterministic pre-dispatch rejection scenario on Day 250/255 for ins (PO-backed)
        if day_idx == 250:
            med_ins = _medicine_by_id("ins")
            b_rej = add_batch(
                facility_id="depot-01",
                medicine_id="ins",
                batch_number="INS-NEAREXP-REJ",
                quantity_on_hand=8,
                expiry_date=current_date + timedelta(days=13),
                received_date=current_date,
                created_day=current_date,
            )
            record_delivered_scenario_po(
                facility_id="depot-01",
                medicine=med_ins,
                batch=b_rej,
                delivery_date=current_date,
                quantity=8,
            )
            receipts_map[("depot-01", "ins")] += 8
            log_activity(
                day=current_date,
                event_type="stock_received",
                title="Short-shelf-life depot lot received",
                detail=f"8 units · {b_rej.batch_number}",
                facility_id="depot-01",
                medicine_id="ins",
                hour=9,
            )

        if day_idx == 255:
            rej_batch = next(
                (b for b in batches_by_key[("depot-01", "ins")] if b.batch_number == "INS-NEAREXP-REJ"),
                None,
            )
            if rej_batch is not None and rej_batch.status == "active" and rej_batch.quantity_on_hand >= 6:
                rej_batch.quantity_reserved += 6
                req_id_rej = f"REQ-{current_date.strftime('%y%m%d')}-{next_req_seq:04d}"
                next_req_seq += 1
                stock_transfers.append(
                    StockTransferRecord(
                        id=next_transfer_id,
                        source_facility_id="depot-01",
                        target_facility_id="phc-01",
                        medicine_id="ins",
                        source_batch_id=rej_batch.id,
                        destination_batch_id=None,
                        quantity=6,
                        status="authorised",
                        request_group_id=req_id_rej,
                        authorised_by="Alex Morgan",
                        requested_at=_sim_ts(current_date, 14, 15),
                        authorised_at=_sim_ts(current_date, 14, 20),
                        dispatched_at=None,
                        completed_at=None,
                        scheduled_dispatch_date=current_date + timedelta(days=2),
                        scheduled_arrival_date=current_date + timedelta(days=3),
                    )
                )
                next_transfer_id += 1

        # 6c. PHC replenishment policy (from depot-01)
        for fac in FACILITIES:
            if fac.facility_type != "phc":
                continue
            for med in MEDICINES:
                if (
                    is_spike_suppressed(fac.id, med.id, day_idx)
                    or is_expiry_replenish_paused(fac.id, med.id, day_idx)
                    or is_under_order_cooldown(fac.id, med.id, day_idx)
                ):
                    continue

                prior_rows = [
                    r
                    for r in daily_by_key[(fac.id, med.id)]
                    if (current_date - timedelta(days=14)) <= r.date < current_date
                    and is_uncensored_observation(r)
                ]
                est_daily = (
                    sum(r.units_dispensed for r in prior_rows) / len(prior_rows)
                    if prior_rows
                    else med.network_daily_base * fac.demand_share * fac.medicine_multipliers.get(med.id, 1.0)
                )

                current_usable = batch_usable_total(fac.id, med.id, current_date)
                pending_in = active_in_transit_to(fac.id, med.id)
                reorder_point = est_daily * (med.safety_buffer_days * 0.65)

                under_win = under_order_by_day.get((fac.id, med.id, day_idx))
                should_order = (current_usable + pending_in) <= reorder_point or under_win is not None

                if not should_order:
                    continue

                target_qty = max(
                    1,
                    math.ceil(
                        est_daily * (med.target_coverage_days + fac.transit_days_from_depot)
                        - current_usable
                        - pending_in
                    ),
                )

                if under_win is not None:
                    order_qty = max(1, math.floor(target_qty * under_win.order_fraction))
                    procurement_drafts.append(
                        ProcurementDraftRecord(
                            id=next_draft_id,
                            facility_id=fac.id,
                            medicine_id=med.id,
                            source_facility_id="depot-01",
                            action_type="redistribution",
                            recommended_units=target_qty,
                            draft_units=order_qty,
                            status="submitted",
                            updated_at=_sim_ts(current_date, 14, 30),
                        )
                    )
                    next_draft_id += 1
                else:
                    order_qty = target_qty

                is_snapshot_day = day_idx == history_days - 1
                dispatch_date = current_date + timedelta(days=1)
                arrival_date = dispatch_date + timedelta(days=fac.transit_days_from_depot)

                allocations = find_eligible_depot_batches(
                    medicine_id=med.id,
                    quantity=order_qty,
                    expected_arrival_date=arrival_date,
                    day=current_date,
                )
                allocated_total = sum(qty for _, qty in allocations)
                if allocations and allocated_total > 0 and not (is_snapshot_day and med.id == "amx"):
                    req_group_id = f"REQ-{current_date.strftime('%y%m%d')}-{next_req_seq:04d}"
                    next_req_seq += 1
                    for idx_alloc, (depot_batch, alloc_qty) in enumerate(allocations):
                        depot_batch.quantity_reserved += alloc_qty
                        depot_batch.updated_at = _sim_ts(current_date, 14, 45)
                        tr_status = "authorised"
                        tr_dispatched_at = None
                        tr_dispatch_date = dispatch_date
                        tr_arrival_date = arrival_date
                        if (
                            is_snapshot_day
                            and idx_alloc == 0
                            and not any(t.status == "in_transit" for t in stock_transfers)
                        ):
                            depot_batch.quantity_on_hand -= alloc_qty
                            depot_batch.quantity_reserved -= alloc_qty
                            if depot_batch.quantity_on_hand == 0 and depot_batch.quantity_reserved == 0:
                                depot_batch.status = "depleted"
                            tr_status = "in_transit"
                            tr_dispatched_at = _sim_ts(current_date, 15, 0)
                            transfers_out_map[("depot-01", med.id)] += alloc_qty
                            tr_dispatch_date = current_date
                            tr_arrival_date = current_date + timedelta(days=fac.transit_days_from_depot)

                        stock_transfers.append(
                            StockTransferRecord(
                                id=next_transfer_id,
                                source_facility_id="depot-01",
                                target_facility_id=fac.id,
                                medicine_id=med.id,
                                source_batch_id=depot_batch.id,
                                destination_batch_id=None,
                                quantity=alloc_qty,
                                status=tr_status,
                                request_group_id=req_group_id,
                                authorised_by="Alex Morgan",
                                requested_at=_sim_ts(current_date, 14, 40),
                                authorised_at=_sim_ts(current_date, 14, 45),
                                dispatched_at=tr_dispatched_at,
                                completed_at=None,
                                scheduled_dispatch_date=tr_dispatch_date,
                                scheduled_arrival_date=tr_arrival_date,
                            )
                        )
                        next_transfer_id += 1
                else:
                    recent_rec = any(
                        tr.target_facility_id == fac.id
                        and tr.medicine_id == med.id
                        and tr.status == "recommended"
                        and (current_date - tr.requested_at.date()).days < 5
                        for tr in stock_transfers
                    )
                    if not recent_rec or is_snapshot_day:
                        req_group_id = f"REQ-{current_date.strftime('%y%m%d')}-{next_req_seq:04d}"
                        next_req_seq += 1
                        stock_transfers.append(
                            StockTransferRecord(
                                id=next_transfer_id,
                                source_facility_id="depot-01",
                                target_facility_id=fac.id,
                                medicine_id=med.id,
                                source_batch_id=None,
                                destination_batch_id=None,
                                quantity=order_qty,
                                status="recommended",
                                request_group_id=req_group_id,
                                authorised_by=None,
                                requested_at=_sim_ts(current_date, 14, 40),
                                authorised_at=None,
                                dispatched_at=None,
                                completed_at=None,
                            )
                        )
                        next_transfer_id += 1

        # 6d. Depot supplier PO placement policy
        for med in MEDICINES:
            if is_depot_po_halted(med.id, day_idx):
                continue
            delay_win = delay_by_day.get((med.id, day_idx))
            if any(
                dw.medicine_id == med.id and (dw.trigger_day_idx - 24) <= day_idx < dw.trigger_day_idx
                for dw in SUPPLIER_DELAY_WINDOWS
            ):
                continue

            depot_usable = batch_usable_total("depot-01", med.id, current_date)
            in_flight = open_po_qty_for(med.id)
            sup = _supplier_by_id(med.preferred_supplier_id)
            depot_rop = med.network_daily_base * (sup.expected_lead_time_days + 14)

            if (depot_usable + in_flight) <= depot_rop or delay_win is not None:
                po_qty = max(100, math.ceil(med.network_daily_base * 36 - depot_usable - in_flight))
                if delay_win is not None:
                    place_po(
                        medicine=med,
                        day=current_date,
                        day_idx=day_idx,
                        quantity_ordered=po_qty,
                        delay_days=delay_win.delay_days,
                        force_open_past_snapshot=delay_win.open_at_snapshot,
                    )
                else:
                    place_po(
                        medicine=med,
                        day=current_date,
                        day_idx=day_idx,
                        quantity_ordered=po_qty,
                    )

        # 7. Daily physical reconciliation, usable closing stock, and point-in-time depletion attribution
        for fac in FACILITIES:
            for med in MEDICINES:
                key = (fac.id, med.id)
                opening = opening_map[key]
                rec = receipts_map[key]
                t_in = transfers_in_map[key]
                gain = gains_map[key]
                disp = dispensed_map[key]
                t_out = transfers_out_map[key]
                loss = losses_map[key]

                if fac.facility_type == "district_depot":
                    assert disp == 0, "District depot must have zero patient dispensing"

                closing = opening + rec + t_in + gain - disp - t_out - loss
                assert closing == batch_physical_total(fac.id, med.id), (
                    f"Batch-to-ledger tie-out mismatch for {key} on {current_date}"
                )
                usable_closing = batch_usable_total(fac.id, med.id, current_date)
                assert 0 <= usable_closing <= closing

                row_obj = DailyConsumptionRecord(
                    id=next_daily_id,
                    facility_id=fac.id,
                    medicine_id=med.id,
                    date=current_date,
                    opening_stock=opening,
                    receipts=rec,
                    transfers_in=t_in,
                    adjustment_gains=gain,
                    units_dispensed=disp,
                    transfers_out=t_out,
                    adjustment_losses=loss,
                    closing_stock=closing,
                    usable_closing_stock=usable_closing,
                    is_synthetic=True,
                )
                next_daily_id += 1
                daily_records.append(row_obj)
                daily_by_key[key].append(row_obj)

                if fac.facility_type == "phc":
                    open_state = open_stockout_state[key]
                    if usable_closing == 0 and open_state is None:
                        # Evaluate cause strictly at open_start using point-in-time operational state
                        sup = _supplier_by_id(med.preferred_supplier_id)
                        scoped_history = daily_by_key[key] + daily_by_key[("depot-01", med.id)]
                        open_cause, open_notes = attribute_stockout_cause(
                            facility_id=fac.id,
                            medicine_id=med.id,
                            event_date=current_date,
                            daily_history=scoped_history,
                            batches=batches_by_key[key],
                            purchase_orders=purchase_orders,
                            stock_transfers=stock_transfers,
                            procurement_drafts=procurement_drafts,
                            medicine=med,
                            expected_lead_time_days=sup.expected_lead_time_days,
                            transit_days_from_depot=fac.transit_days_from_depot,
                        )
                        open_stockout_state[key] = (current_date, open_cause, open_notes)
                    elif usable_closing > 0 and open_state is not None:
                        open_start, open_cause, open_notes = open_state
                        ev_end = current_date - timedelta(days=1)
                        ev_days = (ev_end - open_start).days + 1
                        est_unmet = estimate_operational_unmet_units(
                            facility_id=fac.id,
                            medicine_id=med.id,
                            start_date=open_start,
                            end_date=ev_end,
                            daily_history=daily_by_key[key],
                        )
                        stockout_events.append(
                            StockoutEventRecord(
                                id=next_stockout_id,
                                facility_id=fac.id,
                                medicine_id=med.id,
                                start_date=open_start,
                                end_date=ev_end,
                                stockout_days=ev_days,
                                estimated_unmet_units=est_unmet,
                                cause=open_cause,
                                notes=open_notes,
                                created_at=_sim_ts(ev_end, 18, 0),
                            )
                        )
                        next_stockout_id += 1
                        open_stockout_state[key] = None

    # Finalize open depletion events active on snapshot_date (end_date=None)
    for fac in FACILITIES:
        if fac.facility_type != "phc":
            continue
        for med in MEDICINES:
            key = (fac.id, med.id)
            open_state = open_stockout_state[key]
            if open_state is not None:
                open_start, open_cause, open_notes = open_state
                ev_days = (snapshot_date - open_start).days + 1
                est_unmet = estimate_operational_unmet_units(
                    facility_id=fac.id,
                    medicine_id=med.id,
                    start_date=open_start,
                    end_date=snapshot_date,
                    daily_history=daily_by_key[key],
                )
                stockout_events.append(
                    StockoutEventRecord(
                        id=next_stockout_id,
                        facility_id=fac.id,
                        medicine_id=med.id,
                        start_date=open_start,
                        end_date=None,
                        stockout_days=ev_days,
                        estimated_unmet_units=est_unmet,
                        cause=open_cause,
                        notes=open_notes,
                        created_at=_sim_ts(snapshot_date, 18, 0),
                    )
                )
                next_stockout_id += 1

    # Operationally derive snapshot ProcurementDraftItem records (two-stage earmarking)
    snapshot_drafts = build_snapshot_procurement_drafts(
        reference_date=snapshot_date,
        facilities=FACILITIES,
        medicines=MEDICINES,
        suppliers_by_id=suppliers_by_id,
        batches=batches,
        daily_by_key=daily_by_key,
        stock_transfers=stock_transfers,
        purchase_orders=purchase_orders,
        existing_drafts=procurement_drafts,
        start_draft_id=next_draft_id,
        max_drafts=2,
    )
    procurement_drafts.extend(snapshot_drafts)

    # Verify global network-wide conservation invariant
    total_receipts = sum(r.receipts for r in daily_records)
    total_gains = sum(r.adjustment_gains for r in daily_records)
    total_dispensed = sum(r.units_dispensed for r in daily_records)
    total_losses = sum(r.adjustment_losses for r in daily_records)
    final_closing_total = sum(r.closing_stock for r in daily_records if r.date == snapshot_date)
    in_transit_total = sum(tr.quantity for tr in stock_transfers if tr.status == "in_transit")

    lhs = initial_stock_total + total_receipts + total_gains - total_dispensed - total_losses
    rhs = final_closing_total + in_transit_total
    assert lhs == rhs, f"Network conservation violated: {lhs} != {rhs}"

    ground_truth_df = pd.DataFrame(ground_truth_rows)

    return SimulationResult(
        simulator_version=SIMULATOR_VERSION,
        catalog_version=CATALOG_VERSION,
        snapshot_date=snapshot_date,
        history_start_date=start_date,
        history_end_date=snapshot_date,
        history_days=history_days,
        seed=seed,
        facilities=facilities_rows,
        suppliers=suppliers_rows,
        medicines=medicines_rows,
        inventory_batches=[b.to_dict() for b in batches],
        daily_consumption=[r.to_dict() for r in daily_records],
        stockout_events=[e.to_dict() for e in stockout_events],
        purchase_orders=[p.to_dict() for p in purchase_orders],
        stock_transfers=[t.to_dict() for t in stock_transfers],
        procurement_draft_items=[d.to_dict() for d in procurement_drafts],
        activity_logs=[a.to_dict() for a in activity_logs],
        ground_truth_df=ground_truth_df,
        initial_physical_stock_total=initial_stock_total,
    )
