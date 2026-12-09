"""Phase 1 tests for Step 2B catalog, simulator, fingerprinting, and ground-truth isolation."""

import ast
import inspect
import textwrap
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import Session
import pytest

from app.core.config import BACKEND_DIR
from app.data_gen.catalog import (
    CATALOG_VERSION,
    FACILITIES,
    MEDICINES,
    SUPPLIERS,
    TRANSFER_SAFETY_MARGIN_DAYS,
)
from app.data_gen.fingerprint import (
    compute_operational_db_fingerprint,
    compute_simulation_fingerprint,
    compute_simulation_tables_fingerprint,
)
from app.data_gen.simulator import (
    SIMULATOR_VERSION,
    BatchRecord,
    DailyConsumptionRecord,
    ProcurementDraftRecord,
    PurchaseOrderRecord,
    SimulationResult,
    StockTransferRecord,
    attribute_stockout_cause,
    build_snapshot_procurement_drafts,
    can_reserve_batch_for_transfer,
    complete_transfer,
    estimate_operational_unmet_units,
    is_uncensored_observation,
    outstanding_po_quantity,
    run_simulation,
)
from app.db.models import (
    ActivityLog,
    DailyConsumption,
    Facility,
    InventoryBatch,
    Medicine,
    ProcurementDraftItem,
    PurchaseOrder,
    StockoutEvent,
    StockTransfer,
    Supplier,
    calculate_physical_stock,
    calculate_usable_stock,
)


def _persist_simulation_to_disposable_db(session: Session, sim: SimulationResult) -> None:
    """Insert a SimulationResult into an isolated disposable SQLite DB session."""
    session.add_all([Facility(**row) for row in sim.facilities])
    session.add_all([Supplier(**row) for row in sim.suppliers])
    session.add_all([Medicine(**row) for row in sim.medicines])
    session.flush()

    session.add_all([InventoryBatch(**row) for row in sim.inventory_batches])
    session.flush()

    session.add_all([PurchaseOrder(**row) for row in sim.purchase_orders])
    session.add_all([StockTransfer(**row) for row in sim.stock_transfers])
    session.add_all([DailyConsumption(**row) for row in sim.daily_consumption])
    session.add_all([StockoutEvent(**row) for row in sim.stockout_events])
    session.add_all([ProcurementDraftItem(**row) for row in sim.procurement_draft_items])
    session.add_all([ActivityLog(**row) for row in sim.activity_logs])
    session.commit()


def _ts(day: date, hour: int = 12) -> datetime:
    return datetime(day.year, day.month, day.day, hour, 0, tzinfo=timezone.utc)


def _make_daily(
    *,
    day: date,
    dispensed: int,
    closing: int,
    usable_closing: int,
    facility_id: str = "phc-01",
    medicine_id: str = "amx",
    losses: int = 0,
) -> DailyConsumptionRecord:
    return DailyConsumptionRecord(
        id=1,
        facility_id=facility_id,
        medicine_id=medicine_id,
        date=day,
        opening_stock=closing + dispensed + losses,
        receipts=0,
        transfers_in=0,
        adjustment_gains=0,
        units_dispensed=dispensed,
        transfers_out=0,
        adjustment_losses=losses,
        closing_stock=closing,
        usable_closing_stock=usable_closing,
        is_synthetic=True,
    )


def test_catalog_and_series_counts() -> None:
    """Verify exact 5 facilities, 3 suppliers, 6 medicines, 30 series, and 13,500 daily rows."""
    assert CATALOG_VERSION == "1.0.0"
    assert SIMULATOR_VERSION == "1.0.0"
    assert len(FACILITIES) == 5
    assert sum(1 for f in FACILITIES if f.facility_type == "district_depot") == 1
    assert sum(1 for f in FACILITIES if f.facility_type == "phc") == 4
    assert len(SUPPLIERS) == 3
    assert len(MEDICINES) == 6

    sim = run_simulation()
    counts = sim.table_counts()
    assert counts["facilities"] == 5
    assert counts["suppliers"] == 3
    assert counts["medicines"] == 6
    assert counts["daily_consumption"] == 13_500

    series_keys = {(r["facility_id"], r["medicine_id"]) for r in sim.daily_consumption}
    assert len(series_keys) == 30


def test_date_continuity_and_depot_zero_dispensing() -> None:
    """Verify 450 contiguous dates per series, continuity, and depot zero dispensing."""
    sim = run_simulation()
    expected_dates = [date(2025, 4, 3) + timedelta(days=i) for i in range(450)]
    assert sim.history_start_date == date(2025, 4, 3)
    assert sim.history_end_date == date(2026, 6, 26)
    assert expected_dates[-1] == date(2026, 6, 26)

    by_series: dict[tuple[str, str], list[dict]] = {}
    for row in sim.daily_consumption:
        by_series.setdefault((row["facility_id"], row["medicine_id"]), []).append(row)

    depot_rows = 0
    for (fac_id, _med_id), rows in by_series.items():
        rows.sort(key=lambda r: r["date"])
        assert [r["date"] for r in rows] == expected_dates
        for i in range(1, len(rows)):
            assert rows[i]["opening_stock"] == rows[i - 1]["closing_stock"]
        if fac_id == "depot-01":
            depot_rows += len(rows)
            assert all(r["units_dispensed"] == 0 for r in rows)

    assert depot_rows == 2_700


def test_reconciliation_batch_tie_out_po_receipts_and_conservation() -> None:
    """Verify row reconciliation, strict PO-receipt tie-out, batch tie-out, and conservation."""
    sim = run_simulation()

    for r in sim.daily_consumption:
        expected_closing = (
            r["opening_stock"]
            + r["receipts"]
            + r["transfers_in"]
            + r["adjustment_gains"]
            - r["units_dispensed"]
            - r["transfers_out"]
            - r["adjustment_losses"]
        )
        assert r["closing_stock"] == expected_closing
        assert 0 <= r["usable_closing_stock"] <= r["closing_stock"]
        assert r["is_synthetic"] is True

    # Strict per-key PO-to-receipts tie-out (every receipt backed by a delivered PO)
    total_receipts = sum(r["receipts"] for r in sim.daily_consumption)
    delivered_pos = [p for p in sim.purchase_orders if p["status"] == "delivered"]
    assert len(delivered_pos) > 0
    assert total_receipts == sum(p["quantity_delivered"] or 0 for p in delivered_pos)

    receipts_by_key: dict[tuple[str, str, date], int] = {}
    for r in sim.daily_consumption:
        if r["receipts"] > 0:
            key = (r["facility_id"], r["medicine_id"], r["date"])
            receipts_by_key[key] = receipts_by_key.get(key, 0) + r["receipts"]

    delivered_po_by_key: dict[tuple[str, str, date], int] = {}
    batches_by_id = {b["id"]: b for b in sim.inventory_batches}
    seen_received_batches: set[int] = set()
    for po in sim.purchase_orders:
        if po["status"] == "delivered":
            assert po["received_batch_id"] is not None
            assert po["received_batch_id"] not in seen_received_batches
            seen_received_batches.add(po["received_batch_id"])
            assert po["actual_delivery_date"] is not None
            batch = batches_by_id[po["received_batch_id"]]
            assert batch["facility_id"] == po["facility_id"]
            assert batch["medicine_id"] == po["medicine_id"]
            assert po["actual_delivery_date"] == batch["received_date"]
            assert po["quantity_delivered"] == po["quantity_ordered"]
            key = (po["facility_id"], po["medicine_id"], po["actual_delivery_date"])
            delivered_po_by_key[key] = delivered_po_by_key.get(key, 0) + (
                po["quantity_delivered"] or 0
            )
        else:
            assert po["received_batch_id"] is None
            assert po["actual_delivery_date"] is None
            assert po["quantity_delivered"] is None

    assert receipts_by_key == delivered_po_by_key

    # Day 1 opening stock equals initial batches (not double-counted)
    initial_batches = [
        b for b in sim.inventory_batches if b["received_date"] < sim.history_start_date
    ]
    assert len({(b["facility_id"], b["medicine_id"]) for b in initial_batches}) == 30
    assert sim.initial_physical_stock_total > 0

    day1_rows = [r for r in sim.daily_consumption if r["date"] == sim.history_start_date]
    assert sum(r["opening_stock"] for r in day1_rows) == sim.initial_physical_stock_total
    assert sum(r["receipts"] for r in day1_rows) == sum(
        po["quantity_delivered"] or 0
        for po in delivered_pos
        if po["actual_delivery_date"] == sim.history_start_date
    )
    assert sum(r["adjustment_gains"] for r in day1_rows) == 0

    # Physical & usable stock tie-out on snapshot date across all 30 series
    orm_batches = [InventoryBatch(**b) for b in sim.inventory_batches]
    snapshot_rows = {
        (r["facility_id"], r["medicine_id"]): r
        for r in sim.daily_consumption
        if r["date"] == sim.snapshot_date
    }
    for (fac_id, med_id), row in snapshot_rows.items():
        phys = calculate_physical_stock(
            orm_batches,
            facility_id=fac_id,
            medicine_id=med_id,
            reference_date=sim.snapshot_date,
        )
        usable = calculate_usable_stock(
            orm_batches,
            facility_id=fac_id,
            medicine_id=med_id,
            reference_date=sim.snapshot_date,
        )
        assert row["closing_stock"] == phys
        assert row["usable_closing_stock"] == usable
        assert usable <= phys

    phc2_par = snapshot_rows[("phc-02", "par")]
    assert phc2_par["usable_closing_stock"] < phc2_par["closing_stock"]

    # Network-wide conservation including in-transit transfers
    in_transit_qty = sum(
        t["quantity"] for t in sim.stock_transfers if t["status"] == "in_transit"
    )
    assert in_transit_qty > 0
    total_gains = sum(r["adjustment_gains"] for r in sim.daily_consumption)
    total_dispensed = sum(r["units_dispensed"] for r in sim.daily_consumption)
    total_losses = sum(r["adjustment_losses"] for r in sim.daily_consumption)
    final_closing = sum(r["closing_stock"] for r in snapshot_rows.values())

    assert (
        sim.initial_physical_stock_total + total_receipts + total_gains - total_dispensed - total_losses
        == final_closing + in_transit_qty
    )


def test_transfer_eligibility_expiry_rejection_and_merge_safety() -> None:
    """Verify transfer eligibility, rejected near-expiry transfers, and quarantined/expired merge guards."""
    ref = date(2026, 6, 1)
    arrival = date(2026, 6, 2)

    active_ok = BatchRecord(
        id=1,
        facility_id="depot-01",
        medicine_id="ins",
        batch_number="OK-1",
        quantity_on_hand=50,
        quantity_reserved=10,
        expiry_date=arrival + timedelta(days=TRANSFER_SAFETY_MARGIN_DAYS + 1),
        received_date=date(2026, 5, 1),
        status="active",
        quarantined_at=None,
        reviewed_at=None,
        created_at=_ts(ref),
        updated_at=_ts(ref),
    )
    assert can_reserve_batch_for_transfer(
        active_ok,
        quantity=40,
        expected_arrival_date=arrival,
        source_facility_id="depot-01",
        target_facility_id="phc-01",
    )
    assert not can_reserve_batch_for_transfer(
        active_ok,
        quantity=41,
        expected_arrival_date=arrival,
        source_facility_id="depot-01",
        target_facility_id="phc-01",
    )
    assert not can_reserve_batch_for_transfer(
        active_ok,
        quantity=10,
        expected_arrival_date=arrival,
        source_facility_id="depot-01",
        target_facility_id="depot-01",
    )
    for status_name in ("quarantined", "expired", "depleted"):
        bad_status = BatchRecord(**{**active_ok.to_dict(), "status": status_name})
        assert not can_reserve_batch_for_transfer(
            bad_status,
            quantity=10,
            expected_arrival_date=arrival,
            source_facility_id="depot-01",
            target_facility_id="phc-01",
        )
    short_dated = BatchRecord(
        **{
            **active_ok.to_dict(),
            "expiry_date": arrival + timedelta(days=TRANSFER_SAFETY_MARGIN_DAYS),
        }
    )
    assert not can_reserve_batch_for_transfer(
        short_dated,
        quantity=10,
        expected_arrival_date=arrival,
        source_facility_id="depot-01",
        target_facility_id="phc-01",
    )

    # Destination merge guard: refuse merging into quarantined or expired batches
    def _dummy_create(**kwargs) -> BatchRecord:
        return BatchRecord(
            id=99,
            facility_id=kwargs["facility_id"],
            medicine_id=kwargs["medicine_id"],
            batch_number=kwargs["batch_number"],
            quantity_on_hand=kwargs["quantity_on_hand"],
            quantity_reserved=0,
            expiry_date=kwargs["expiry_date"],
            received_date=kwargs["received_date"],
            status="active",
            quarantined_at=None,
            reviewed_at=None,
            created_at=_ts(arrival),
            updated_at=_ts(arrival),
        )

    for forbidden_status in ("quarantined", "expired"):
        tr = StockTransferRecord(
            id=1,
            source_facility_id="depot-01",
            target_facility_id="phc-01",
            medicine_id="ins",
            source_batch_id=1,
            destination_batch_id=None,
            quantity=10,
            status="in_transit",
            request_group_id="REQ-1",
            authorised_by="Alex Morgan",
            requested_at=_ts(ref),
            authorised_at=_ts(ref),
            dispatched_at=_ts(ref),
            completed_at=None,
        )
        dest_bad = BatchRecord(
            id=2,
            facility_id="phc-01",
            medicine_id="ins",
            batch_number="OK-1",
            quantity_on_hand=5 if forbidden_status == "quarantined" else 0,
            quantity_reserved=0,
            expiry_date=active_ok.expiry_date,
            received_date=date(2026, 5, 10),
            status=forbidden_status,
            quarantined_at=ref if forbidden_status == "quarantined" else None,
            reviewed_at=None,
            created_at=_ts(ref),
            updated_at=_ts(ref),
        )
        with pytest.raises(ValueError, match=forbidden_status):
            complete_transfer(
                transfer=tr,
                source_batch=active_ok,
                destination_batches=[dest_bad],
                current_date=arrival,
                create_batch_fn=_dummy_create,
            )

    # Valid merge into depleted destination batch reactivates it preserving expiry
    tr_ok = StockTransferRecord(
        id=2,
        source_facility_id="depot-01",
        target_facility_id="phc-01",
        medicine_id="ins",
        source_batch_id=1,
        destination_batch_id=None,
        quantity=12,
        status="in_transit",
        request_group_id="REQ-2",
        authorised_by="Alex Morgan",
        requested_at=_ts(ref),
        authorised_at=_ts(ref),
        dispatched_at=_ts(ref),
        completed_at=None,
    )
    dest_depleted = BatchRecord(
        id=3,
        facility_id="phc-01",
        medicine_id="ins",
        batch_number="OK-1",
        quantity_on_hand=0,
        quantity_reserved=0,
        expiry_date=active_ok.expiry_date,
        received_date=date(2026, 5, 10),
        status="depleted",
        quarantined_at=None,
        reviewed_at=None,
        created_at=_ts(ref),
        updated_at=_ts(ref),
    )
    merged = complete_transfer(
        transfer=tr_ok,
        source_batch=active_ok,
        destination_batches=[dest_depleted],
        current_date=arrival,
        create_batch_fn=_dummy_create,
    )
    assert merged.status == "active"
    assert merged.quantity_on_hand == 12
    assert merged.expiry_date == active_ok.expiry_date
    assert tr_ok.status == "completed"

    # Confirm simulation rejected near-expiry transfer and reservations tie out
    sim = run_simulation()
    assert any(t["status"] == "rejected" for t in sim.stock_transfers)
    assert any(a["event_type"] == "transfer_rejected" for a in sim.activity_logs)
    reserved_by_batch: dict[int, int] = {}
    for t in sim.stock_transfers:
        if t["status"] == "authorised" and t["source_batch_id"] is not None:
            reserved_by_batch[t["source_batch_id"]] = (
                reserved_by_batch.get(t["source_batch_id"], 0) + t["quantity"]
            )
    for b in sim.inventory_batches:
        assert b["quantity_reserved"] == reserved_by_batch.get(b["id"], 0)


def test_event_lifecycle_and_snapshot_open_events() -> None:
    """Verify depletion events open iff usable_closing_stock == 0 and close on recovery - 1."""
    sim = run_simulation()
    usable_map = {
        (r["facility_id"], r["medicine_id"], r["date"]): r["usable_closing_stock"]
        for r in sim.daily_consumption
    }

    assert len(sim.stockout_events) >= 5
    open_events = [e for e in sim.stockout_events if e["end_date"] is None]
    assert len(open_events) >= 1

    for ev in sim.stockout_events:
        fac_id = ev["facility_id"]
        med_id = ev["medicine_id"]
        start = ev["start_date"]
        end = ev["end_date"] or sim.snapshot_date
        assert ev["stockout_days"] == (end - start).days + 1
        for offset in range(ev["stockout_days"]):
            assert usable_map[(fac_id, med_id, start + timedelta(days=offset))] == 0
        if start > sim.history_start_date:
            assert usable_map[(fac_id, med_id, start - timedelta(days=1))] > 0
        if ev["end_date"] is not None:
            assert usable_map[(fac_id, med_id, ev["end_date"] + timedelta(days=1))] > 0


def test_operational_estimated_unmet_and_insufficient_baseline() -> None:
    """Verify 28-day uncensored baseline unmet estimate and <3 observation None fallback."""
    start = date(2026, 6, 10)
    history = [
        _make_daily(day=start - timedelta(days=10), dispensed=18, closing=50, usable_closing=50),
        _make_daily(day=start - timedelta(days=8), dispensed=22, closing=40, usable_closing=40),
        _make_daily(day=start - timedelta(days=5), dispensed=20, closing=30, usable_closing=30),
        _make_daily(day=start - timedelta(days=3), dispensed=20, closing=20, usable_closing=20),
        _make_daily(day=start - timedelta(days=2), dispensed=0, closing=40, usable_closing=0),
        _make_daily(day=start, dispensed=5, closing=0, usable_closing=0),
        _make_daily(day=start + timedelta(days=1), dispensed=0, closing=0, usable_closing=0),
    ]
    assert not is_uncensored_observation(history[4])
    assert (
        estimate_operational_unmet_units(
            facility_id="phc-01",
            medicine_id="amx",
            start_date=start,
            end_date=start + timedelta(days=1),
            daily_history=history,
        )
        == 35
    )

    insufficient_history = [
        _make_daily(day=start - timedelta(days=5), dispensed=20, closing=30, usable_closing=30),
        _make_daily(day=start - timedelta(days=4), dispensed=20, closing=20, usable_closing=20),
        _make_daily(day=start - timedelta(days=3), dispensed=2, closing=20, usable_closing=0),
        _make_daily(day=start - timedelta(days=2), dispensed=1, closing=20, usable_closing=0),
        _make_daily(day=start, dispensed=0, closing=0, usable_closing=0),
    ]
    assert (
        estimate_operational_unmet_units(
            facility_id="phc-01",
            medicine_id="amx",
            start_date=start,
            end_date=start,
            daily_history=insufficient_history,
        )
        is None
    )


def test_supplier_delay_point_in_time_and_future_counterfactual() -> None:
    """Verify point-in-time supplier_delay rules and zero future-delivery leakage."""
    med = MEDICINES[1]  # met (6d expected lead time)
    event_day = date(2025, 9, 29)

    def _po(
        *,
        ordered: date,
        expected: date,
        actual: date | None,
        status: str,
        scheduled: date | None = None,
    ) -> PurchaseOrderRecord:
        return PurchaseOrderRecord(
            id=1,
            order_number="PO-TEST-001",
            facility_id="depot-01",
            medicine_id="met",
            supplier_id="sup-nat",
            received_batch_id=None,
            ordered_date=ordered,
            expected_delivery_date=expected,
            actual_delivery_date=actual,
            quantity_ordered=500,
            quantity_delivered=500 if status == "delivered" else None,
            status=status,
            created_at=_ts(ordered),
            scheduled_delivery_date=scheduled,
        )

    # 1. 16-day in-flight delay (overdue and unfulfilled at event_day)
    po_inflight_16 = _po(
        ordered=event_day - timedelta(days=22),
        expected=event_day - timedelta(days=16),
        actual=None,
        status="delayed",
        scheduled=event_day + timedelta(days=1),
    )
    cause, _ = attribute_stockout_cause(
        facility_id="phc-01",
        medicine_id="met",
        event_date=event_day,
        daily_history=[],
        batches=[],
        purchase_orders=[po_inflight_16],
        stock_transfers=[],
        procurement_drafts=[],
        medicine=med,
        expected_lead_time_days=6,
        transit_days_from_depot=1,
    )
    assert cause == "supplier_delay"

    # 2. Recently delivered late PO within 7-day lookback
    po_recent_late = _po(
        ordered=event_day - timedelta(days=24),
        expected=event_day - timedelta(days=18),
        actual=event_day - timedelta(days=3),
        status="delivered",
    )
    cause_late, _ = attribute_stockout_cause(
        facility_id="phc-01",
        medicine_id="met",
        event_date=event_day,
        daily_history=[],
        batches=[],
        purchase_orders=[po_recent_late],
        stock_transfers=[],
        procurement_drafts=[],
        medicine=med,
        expected_lead_time_days=6,
        transit_days_from_depot=1,
    )
    assert cause_late == "supplier_delay"

    # 3. Stale late PO outside 7-day lookback -> does NOT trigger supplier_delay
    po_stale = _po(
        ordered=event_day - timedelta(days=31),
        expected=event_day - timedelta(days=25),
        actual=event_day - timedelta(days=10),
        status="delivered",
    )
    cause_stale, _ = attribute_stockout_cause(
        facility_id="phc-01",
        medicine_id="met",
        event_date=event_day,
        daily_history=[],
        batches=[],
        purchase_orders=[po_stale],
        stock_transfers=[],
        procurement_drafts=[],
        medicine=med,
        expected_lead_time_days=6,
        transit_days_from_depot=1,
    )
    assert cause_stale == "insufficient_evidence"

    # 4. Future expected delivery exclusion (still on schedule at event_day)
    po_future = _po(
        ordered=event_day - timedelta(days=2),
        expected=event_day + timedelta(days=4),
        actual=None,
        status="in_transit",
        scheduled=event_day + timedelta(days=20),
    )
    cause_future, _ = attribute_stockout_cause(
        facility_id="phc-01",
        medicine_id="met",
        event_date=event_day,
        daily_history=[],
        batches=[],
        purchase_orders=[po_future],
        stock_transfers=[],
        procurement_drafts=[],
        medicine=med,
        expected_lead_time_days=6,
        transit_days_from_depot=1,
    )
    assert cause_future == "insufficient_evidence"

    # 5. End-to-end simulation check for phc-01 met on 2025-09-29 & counterfactual future delivery date
    sim_base = run_simulation()
    met_ev_base = next(
        e
        for e in sim_base.stockout_events
        if e["facility_id"] == "phc-01"
        and e["medicine_id"] == "met"
        and e["start_date"] == date(2025, 9, 29)
    )
    assert met_ev_base["cause"] == "supplier_delay"

    # Delay met PO further into the future (30 days instead of 16 -> arrives 2025-10-14 instead of 2025-09-30)
    sim_later = run_simulation(po_delay_overrides={("met", 158): 30})
    met_ev_later = next(
        e
        for e in sim_later.stockout_events
        if e["facility_id"] == "phc-01"
        and e["medicine_id"] == "met"
        and e["start_date"] == date(2025, 9, 29)
    )
    assert met_ev_later["cause"] == met_ev_base["cause"] == "supplier_delay"
    assert met_ev_later["notes"] == met_ev_base["notes"]


def test_expiry_quarantine_spike_and_insufficient_evidence_boundaries() -> None:
    """Verify separate expiry/quarantine evidence, spike thresholds, and insufficient_evidence."""
    med = MEDICINES[0]  # amx
    event_day = date(2026, 5, 1)

    expired_batch = BatchRecord(
        id=1,
        facility_id="phc-01",
        medicine_id="amx",
        batch_number="AMX-EXP",
        quantity_on_hand=0,
        quantity_reserved=0,
        expiry_date=event_day,
        received_date=date(2026, 1, 1),
        status="expired",
        quarantined_at=None,
        reviewed_at=None,
        created_at=_ts(event_day),
        updated_at=_ts(event_day),
    )
    loss_day = _make_daily(day=event_day, dispensed=5, closing=0, usable_closing=0, losses=20)
    cause_exp, notes_exp = attribute_stockout_cause(
        facility_id="phc-01",
        medicine_id="amx",
        event_date=event_day,
        daily_history=[loss_day],
        batches=[expired_batch],
        purchase_orders=[],
        stock_transfers=[],
        procurement_drafts=[],
        medicine=med,
        expected_lead_time_days=3,
        transit_days_from_depot=1,
    )
    assert cause_exp == "expiry_writeoff"
    assert "Expiry write-off" in notes_exp

    no_loss_day = _make_daily(day=event_day, dispensed=5, closing=0, usable_closing=0, losses=0)
    cause_no_loss, _ = attribute_stockout_cause(
        facility_id="phc-01",
        medicine_id="amx",
        event_date=event_day,
        daily_history=[no_loss_day],
        batches=[expired_batch],
        purchase_orders=[],
        stock_transfers=[],
        procurement_drafts=[],
        medicine=med,
        expected_lead_time_days=3,
        transit_days_from_depot=1,
    )
    assert cause_no_loss == "insufficient_evidence"

    quar_batch = BatchRecord(
        id=2,
        facility_id="phc-01",
        medicine_id="amx",
        batch_number="AMX-QUAR",
        quantity_on_hand=35,
        quantity_reserved=0,
        expiry_date=date(2026, 10, 1),
        received_date=date(2026, 4, 1),
        status="quarantined",
        quarantined_at=event_day - timedelta(days=1),
        reviewed_at=None,
        created_at=_ts(event_day),
        updated_at=_ts(event_day),
    )
    cause_quar, notes_quar = attribute_stockout_cause(
        facility_id="phc-01",
        medicine_id="amx",
        event_date=event_day,
        daily_history=[no_loss_day],
        batches=[quar_batch],
        purchase_orders=[],
        stock_transfers=[],
        procurement_drafts=[],
        medicine=med,
        expected_lead_time_days=3,
        transit_days_from_depot=1,
    )
    assert cause_quar == "expiry_writeoff"
    assert "quarantine" in notes_quar.lower()

    # Demand spike boundaries:
    # (a) < 3 recent uncensored days -> insufficient_evidence
    few_recent = [
        _make_daily(day=event_day - timedelta(days=i), dispensed=10, closing=20, usable_closing=20)
        for i in range(12, 16)
    ] + [
        _make_daily(day=event_day - timedelta(days=i), dispensed=40, closing=20, usable_closing=20)
        for i in range(1, 3)
    ]
    assert (
        attribute_stockout_cause(
            facility_id="phc-01",
            medicine_id="amx",
            event_date=event_day,
            daily_history=few_recent,
            batches=[],
            purchase_orders=[],
            stock_transfers=[],
            procurement_drafts=[],
            medicine=med,
            expected_lead_time_days=3,
            transit_days_from_depot=1,
        )[0]
        == "insufficient_evidence"
    )

    # (b) < 3 baseline uncensored days -> insufficient_evidence
    few_baseline = [
        _make_daily(day=event_day - timedelta(days=i), dispensed=10, closing=20, usable_closing=20)
        for i in range(12, 14)
    ] + [
        _make_daily(day=event_day - timedelta(days=i), dispensed=40, closing=20, usable_closing=20)
        for i in range(1, 5)
    ]
    assert (
        attribute_stockout_cause(
            facility_id="phc-01",
            medicine_id="amx",
            event_date=event_day,
            daily_history=few_baseline,
            batches=[],
            purchase_orders=[],
            stock_transfers=[],
            procurement_drafts=[],
            medicine=med,
            expected_lead_time_days=3,
            transit_days_from_depot=1,
        )[0]
        == "insufficient_evidence"
    )

    # (c) baseline_mean == 0 -> insufficient_evidence
    zero_baseline = [
        _make_daily(day=event_day - timedelta(days=i), dispensed=0, closing=20, usable_closing=20)
        for i in range(12, 16)
    ] + [
        _make_daily(day=event_day - timedelta(days=i), dispensed=20, closing=20, usable_closing=20)
        for i in range(1, 5)
    ]
    assert (
        attribute_stockout_cause(
            facility_id="phc-01",
            medicine_id="amx",
            event_date=event_day,
            daily_history=zero_baseline,
            batches=[],
            purchase_orders=[],
            stock_transfers=[],
            procurement_drafts=[],
            medicine=med,
            expected_lead_time_days=3,
            transit_days_from_depot=1,
        )[0]
        == "insufficient_evidence"
    )

    # (d) 1.44x below threshold vs 1.45x at threshold
    base_100 = [
        _make_daily(day=event_day - timedelta(days=i), dispensed=100, closing=200, usable_closing=200)
        for i in range(12, 16)
    ]
    below_threshold = base_100 + [
        _make_daily(day=event_day - timedelta(days=i), dispensed=144, closing=200, usable_closing=200)
        for i in range(1, 5)
    ]
    assert (
        attribute_stockout_cause(
            facility_id="phc-01",
            medicine_id="amx",
            event_date=event_day,
            daily_history=below_threshold,
            batches=[],
            purchase_orders=[],
            stock_transfers=[],
            procurement_drafts=[],
            medicine=med,
            expected_lead_time_days=3,
            transit_days_from_depot=1,
        )[0]
        == "insufficient_evidence"
    )
    at_threshold = base_100 + [
        _make_daily(day=event_day - timedelta(days=i), dispensed=145, closing=200, usable_closing=200)
        for i in range(1, 5)
    ]
    assert (
        attribute_stockout_cause(
            facility_id="phc-01",
            medicine_id="amx",
            event_date=event_day,
            daily_history=at_threshold,
            batches=[],
            purchase_orders=[],
            stock_transfers=[],
            procurement_drafts=[],
            medicine=med,
            expected_lead_time_days=3,
            transit_days_from_depot=1,
        )[0]
        == "demand_spike"
    )

    # (e) Censored recent observations (closing > 0, usable == 0) cannot fake spike
    censored_recent = base_100 + [
        _make_daily(day=event_day - timedelta(days=i), dispensed=300, closing=20, usable_closing=0)
        for i in range(1, 5)
    ]
    assert (
        attribute_stockout_cause(
            facility_id="phc-01",
            medicine_id="amx",
            event_date=event_day,
            daily_history=censored_recent,
            batches=[],
            purchase_orders=[],
            stock_transfers=[],
            procurement_drafts=[],
            medicine=med,
            expected_lead_time_days=3,
            transit_days_from_depot=1,
        )[0]
        == "insufficient_evidence"
    )

    # (f) Missing draft/order record falls back to insufficient_evidence rather than under_order
    assert (
        attribute_stockout_cause(
            facility_id="phc-01",
            medicine_id="amx",
            event_date=event_day,
            daily_history=base_100,
            batches=[],
            purchase_orders=[],
            stock_transfers=[],
            procurement_drafts=[],
            medicine=med,
            expected_lead_time_days=3,
            transit_days_from_depot=1,
        )[0]
        == "insufficient_evidence"
    )


def test_split_batch_transfer_request_grouping_and_ordering() -> None:
    """Verify request_group_id split aggregation and deterministic creation-order selection."""
    med = MEDICINES[0]  # amx: target_coverage_days=28; transit=1 => req = 29 * 35 = 1015
    event_day = date(2026, 5, 10)
    req_day = event_day - timedelta(days=4)

    baseline = [
        _make_daily(day=req_day - timedelta(days=i), dispensed=35, closing=200, usable_closing=200)
        for i in range(2, 10)
    ] + [_make_daily(day=req_day - timedelta(days=1), dispensed=35, closing=15, usable_closing=15)]
    # observable_req = ceil(35 * 29 - 15) = 1000

    def _tr(tr_id: int, group_id: str, qty: int, req_at: datetime, completed_at: datetime | None = None) -> StockTransferRecord:
        return StockTransferRecord(
            id=tr_id,
            source_facility_id="depot-01",
            target_facility_id="phc-01",
            medicine_id="amx",
            source_batch_id=1,
            destination_batch_id=None,
            quantity=qty,
            status="completed" if completed_at else "in_transit",
            request_group_id=group_id,
            authorised_by="Alex Morgan",
            requested_at=req_at,
            authorised_at=req_at,
            dispatched_at=req_at,
            completed_at=completed_at,
        )

    # 1. Single request split across two batches totaling 1000 -> NOT under_order
    split_full = [
        _tr(1, "REQ-SPLIT", 600, _ts(req_day, 14), _ts(req_day + timedelta(days=1), 11)),
        _tr(2, "REQ-SPLIT", 400, _ts(req_day, 14), _ts(req_day + timedelta(days=1), 11)),
    ]
    assert (
        attribute_stockout_cause(
            facility_id="phc-01",
            medicine_id="amx",
            event_date=event_day,
            daily_history=baseline,
            batches=[],
            purchase_orders=[],
            stock_transfers=split_full,
            procurement_drafts=[],
            medicine=med,
            expected_lead_time_days=3,
            transit_days_from_depot=1,
        )[0]
        == "insufficient_evidence"
    )

    # 2. Single request split across two batches totaling 500 < 1000 -> under_order
    split_under = [
        _tr(1, "REQ-SPLIT-LOW", 300, _ts(req_day, 14), _ts(req_day + timedelta(days=1), 11)),
        _tr(2, "REQ-SPLIT-LOW", 200, _ts(req_day, 14), _ts(req_day + timedelta(days=1), 11)),
    ]
    assert (
        attribute_stockout_cause(
            facility_id="phc-01",
            medicine_id="amx",
            event_date=event_day,
            daily_history=baseline,
            batches=[],
            purchase_orders=[],
            stock_transfers=split_under,
            procurement_drafts=[],
            medicine=med,
            expected_lead_time_days=3,
            transit_days_from_depot=1,
        )[0]
        == "under_order"
    )

    # 3. Two independent requests with IDENTICAL timestamps: must use min(id), NOT alphabetical group_id!
    same_ts = _ts(req_day, 14)
    # Note "REQ-A" < "REQ-Z" alphabetically, but id=11 ("REQ-A") was created AFTER id=10 ("REQ-Z").
    # Prior req (id=10, qty=200) leaves net observable_req = 1000 - 200 = 800; id=11 has 400 < 800 -> under_order.
    same_ts_under = [
        _tr(10, "REQ-Z", 200, same_ts, _ts(req_day + timedelta(days=1), 11)),
        _tr(11, "REQ-A", 400, same_ts, _ts(req_day + timedelta(days=1), 11)),
    ]
    cause_a, notes_a = attribute_stockout_cause(
        facility_id="phc-01",
        medicine_id="amx",
        event_date=event_day,
        daily_history=baseline,
        batches=[],
        purchase_orders=[],
        stock_transfers=same_ts_under,
        procurement_drafts=[],
        medicine=med,
        expected_lead_time_days=3,
        transit_days_from_depot=1,
    )
    assert cause_a == "under_order"
    assert "REQ-A" in notes_a

    # Swap group_ids at identical timestamp: id=11 ("REQ-Z", qty=400 < 800) must now appear in notes_z
    same_ts_swapped_label = [
        _tr(10, "REQ-A", 200, same_ts, _ts(req_day + timedelta(days=1), 11)),
        _tr(11, "REQ-Z", 400, same_ts, _ts(req_day + timedelta(days=1), 11)),
    ]
    cause_z, notes_z = attribute_stockout_cause(
        facility_id="phc-01",
        medicine_id="amx",
        event_date=event_day,
        daily_history=baseline,
        batches=[],
        purchase_orders=[],
        stock_transfers=same_ts_swapped_label,
        procurement_drafts=[],
        medicine=med,
        expected_lead_time_days=3,
        transit_days_from_depot=1,
    )
    assert cause_z == "under_order"
    assert "REQ-Z" in notes_z

    # When latest id=11 meets the net requirement (800 >= 800), NOT under_order
    same_ts_full = [
        _tr(10, "REQ-A", 200, same_ts, _ts(req_day + timedelta(days=1), 11)),
        _tr(11, "REQ-Z", 800, same_ts, _ts(req_day + timedelta(days=1), 11)),
    ]
    assert (
        attribute_stockout_cause(
            facility_id="phc-01",
            medicine_id="amx",
            event_date=event_day,
            daily_history=baseline,
            batches=[],
            purchase_orders=[],
            stock_transfers=same_ts_full,
            procurement_drafts=[],
            medicine=med,
            expected_lead_time_days=3,
            transit_days_from_depot=1,
        )[0]
        == "insufficient_evidence"
    )

    # 4. Two independent requests on same date with different timestamps: later timestamp wins
    diff_ts_same_day = [
        _tr(20, "REQ-EARLY", 400, _ts(req_day, 9), _ts(req_day + timedelta(days=1), 11)),
        _tr(21, "REQ-LATE", 1000, _ts(req_day, 16), _ts(req_day + timedelta(days=1), 11)),
    ]
    assert (
        attribute_stockout_cause(
            facility_id="phc-01",
            medicine_id="amx",
            event_date=event_day,
            daily_history=baseline,
            batches=[],
            purchase_orders=[],
            stock_transfers=diff_ts_same_day,
            procurement_drafts=[],
            medicine=med,
            expected_lead_time_days=3,
            transit_days_from_depot=1,
        )[0]
        == "insufficient_evidence"
    )

    # 5. Concurrent in-transit transfer from earlier request reduces observable_req cleanly
    with_concurrent = [
        _tr(30, "REQ-PRIOR", 400, _ts(req_day - timedelta(days=1), 12), None),
        _tr(31, "REQ-NEW", 600, _ts(req_day, 12), _ts(req_day + timedelta(days=1), 11)),
    ]
    assert (
        attribute_stockout_cause(
            facility_id="phc-01",
            medicine_id="amx",
            event_date=event_day,
            daily_history=baseline,
            batches=[],
            purchase_orders=[],
            stock_transfers=with_concurrent,
            procurement_drafts=[],
            medicine=med,
            expected_lead_time_days=3,
            transit_days_from_depot=1,
        )[0]
        == "insufficient_evidence"
    )


def test_outstanding_po_quantities_and_two_stage_depot_earmarking() -> None:
    """Verify outstanding_po_quantity statuses, no partial double-count, and top-2 depot earmarking."""
    d = date(2026, 6, 26)

    def _po(po_id: int, status: str, ordered: int, delivered: int | None, fac: str = "phc-01", med: str = "sal") -> PurchaseOrderRecord:
        return PurchaseOrderRecord(
            id=po_id,
            order_number=f"PO-{po_id}",
            facility_id=fac,
            medicine_id=med,
            supplier_id="sup-nat",
            received_batch_id=None,
            ordered_date=d - timedelta(days=5),
            expected_delivery_date=d + timedelta(days=1),
            actual_delivery_date=d if status == "delivered" else None,
            quantity_ordered=ordered,
            quantity_delivered=delivered,
            status=status,
            created_at=_ts(d - timedelta(days=5)),
        )

    assert outstanding_po_quantity(_po(1, "ordered", 500, None)) == 500
    assert outstanding_po_quantity(_po(2, "in_transit", 500, 0)) == 500
    assert outstanding_po_quantity(_po(3, "delayed", 500, 200)) == 300
    assert outstanding_po_quantity(_po(4, "delivered", 500, 500)) == 0
    assert outstanding_po_quantity(_po(5, "cancelled", 500, 0)) == 0

    # Test two-stage earmarking across 3 competing PHCs for sal (target_coverage=28, lt=6, transit=1)
    # Daily rate = 10/day across phc-01, phc-02, phc-03
    daily_by_key = {
        (fac, "sal"): [
            _make_daily(
                facility_id=fac,
                medicine_id="sal",
                day=d - timedelta(days=i),
                dispensed=10,
                closing=100,
                usable_closing=100,
            )
            for i in range(1, 10)
        ]
        for fac in ("phc-01", "phc-02", "phc-03")
    }
    # phc-01: usable 10 (1.0d cov) -> Q_red = 290 - 10 = 280
    # phc-02: usable 20 (2.0d cov) -> Q_red = 290 - 20 = 270
    # phc-03: usable 50 (5.0d cov) -> unselected by max_drafts=2!
    # Depot has 300 active long-dated + 200 quarantined + 200 short-dated -> eligible raw = 300
    batches = [
        BatchRecord(1, "phc-01", "sal", "P1", 10, 0, d + timedelta(days=60), d - timedelta(days=10), "active", None, None, _ts(d), _ts(d)),
        BatchRecord(2, "phc-02", "sal", "P2", 20, 0, d + timedelta(days=60), d - timedelta(days=10), "active", None, None, _ts(d), _ts(d)),
        BatchRecord(3, "phc-03", "sal", "P3", 50, 0, d + timedelta(days=60), d - timedelta(days=10), "active", None, None, _ts(d), _ts(d)),
        BatchRecord(4, "depot-01", "sal", "DEP-OK", 350, 50, d + timedelta(days=90), d - timedelta(days=10), "active", None, None, _ts(d), _ts(d)),
        BatchRecord(5, "depot-01", "sal", "DEP-QUAR", 200, 0, d + timedelta(days=90), d - timedelta(days=10), "quarantined", d - timedelta(days=1), None, _ts(d), _ts(d)),
        BatchRecord(6, "depot-01", "sal", "DEP-SHORT", 200, 0, d + timedelta(days=8), d - timedelta(days=10), "active", None, None, _ts(d), _ts(d)),
    ]
    sal_med = next(m for m in MEDICINES if m.id == "sal")
    sup_by_id = {s.id: s for s in SUPPLIERS}
    drafts = build_snapshot_procurement_drafts(
        reference_date=d,
        facilities=[f for f in FACILITIES if f.id in ("phc-01", "phc-02", "phc-03")],
        medicines=[sal_med],
        suppliers_by_id=sup_by_id,
        batches=batches,
        daily_by_key=daily_by_key,
        stock_transfers=[],
        purchase_orders=[],
        existing_drafts=[],
        start_draft_id=1,
        max_drafts=2,
    )
    assert len(drafts) == 2
    assert drafts[0].facility_id == "phc-01"
    assert drafts[0].action_type == "redistribution"
    assert drafts[0].source_facility_id == "depot-01"
    assert drafts[0].recommended_units == 280
    # After phc-01 earmarked 280 of 300 depot units, only 20 remain -> phc-02 needs 270 -> falls back to purchase
    assert drafts[1].facility_id == "phc-02"
    assert drafts[1].action_type == "purchase"
    assert drafts[1].source_facility_id is None
    assert drafts[1].recommended_units == 330  # 10 * (28 + 6 + 1) - 20 = 330

    # Verify partial PO delivery does not double-count already-received stock:
    # phc-01 has usable=200 (incl. 200 partial delivery) + PO(ordered=300, delivered=200) -> net = 200 + 100 = 300
    # If daily=30/day -> coverage = 300/30 = 10d < 14d; Q_po = 30*(28+6+1) - 300 = 1050 - 300 = 750
    daily_partial = {
        ("phc-01", "sal"): [
            _make_daily(facility_id="phc-01", medicine_id="sal", day=d - timedelta(days=i), dispensed=30, closing=200, usable_closing=200)
            for i in range(1, 10)
        ]
    }
    drafts_partial = build_snapshot_procurement_drafts(
        reference_date=d,
        facilities=[f for f in FACILITIES if f.id == "phc-01"],
        medicines=[sal_med],
        suppliers_by_id=sup_by_id,
        batches=[
            BatchRecord(10, "phc-01", "sal", "P-PART", 200, 0, d + timedelta(days=90), d - timedelta(days=1), "active", None, None, _ts(d), _ts(d))
        ],
        daily_by_key=daily_partial,
        stock_transfers=[],
        purchase_orders=[_po(99, "in_transit", 300, 200, fac="phc-01", med="sal")],
        existing_drafts=[],
        start_draft_id=1,
        max_drafts=2,
    )
    assert len(drafts_partial) == 1
    assert drafts_partial[0].recommended_units == 750

    # Verify unselected higher-coverage candidate does not starve lower-priority selected candidate:
    # Suppose phc-01 (1d cov) needs 900 (exceeds depot 120 -> purchase), phc-02 (3d cov) needs 80 (<= 120 -> redistribution),
    # and phc-03 (5d cov) is unselected: phc-02 MUST still receive redistribution using the full 120 depot units.
    daily_unselected = {
        ("phc-01", "sal"): [_make_daily(facility_id="phc-01", medicine_id="sal", day=d - timedelta(days=i), dispensed=40, closing=40, usable_closing=40) for i in range(1, 10)],
        ("phc-02", "sal"): [_make_daily(facility_id="phc-02", medicine_id="sal", day=d - timedelta(days=i), dispensed=10, closing=30, usable_closing=30) for i in range(1, 10)],
        ("phc-03", "sal"): [_make_daily(facility_id="phc-03", medicine_id="sal", day=d - timedelta(days=i), dispensed=10, closing=50, usable_closing=50) for i in range(1, 10)],
    }
    batches_unselected = [
        BatchRecord(1, "phc-01", "sal", "P1", 40, 0, d + timedelta(days=60), d - timedelta(days=10), "active", None, None, _ts(d), _ts(d)),
        BatchRecord(2, "phc-02", "sal", "P2", 210, 0, d + timedelta(days=60), d - timedelta(days=10), "active", None, None, _ts(d), _ts(d)),  # 210/10=21d -> wait, make 120 (12d < 14d), Q_red = 290 - 120 = 170? Wait: 210 is >14d; use 100 (10d < 14d) -> Q_red = 290 - 100 = 190, depot has 200
        BatchRecord(3, "phc-03", "sal", "P3", 120, 0, d + timedelta(days=60), d - timedelta(days=10), "active", None, None, _ts(d), _ts(d)),
        BatchRecord(4, "depot-01", "sal", "DEP-200", 200, 0, d + timedelta(days=90), d - timedelta(days=10), "active", None, None, _ts(d), _ts(d)),
    ]
    # Make phc-02 usable=100 (10d < 14d, Q_red = 290-100 = 190 <= 200) and phc-03 usable=120 (12d, unselected)
    batches_unselected[1].quantity_on_hand = 100
    drafts_unsel = build_snapshot_procurement_drafts(
        reference_date=d,
        facilities=[f for f in FACILITIES if f.id in ("phc-01", "phc-02", "phc-03")],
        medicines=[sal_med],
        suppliers_by_id=sup_by_id,
        batches=batches_unselected,
        daily_by_key=daily_unselected,
        stock_transfers=[],
        purchase_orders=[],
        existing_drafts=[],
        start_draft_id=1,
        max_drafts=2,
    )
    assert len(drafts_unsel) == 2
    assert drafts_unsel[0].facility_id == "phc-01"
    assert drafts_unsel[0].action_type == "purchase"
    assert drafts_unsel[1].facility_id == "phc-02"
    assert drafts_unsel[1].action_type == "redistribution"
    assert drafts_unsel[1].recommended_units == 190

    # Verify simulated snapshot draft items match operational bounds
    sim = run_simulation()
    snap_drafts = [dr for dr in sim.procurement_draft_items if dr["status"] == "draft"]
    assert 1 <= len(snap_drafts) <= 2
    for dr in snap_drafts:
        assert 1 <= dr["recommended_units"] <= 999_999
        assert dr["draft_units"] == dr["recommended_units"]


def test_simulation_causes_and_ground_truth_counterfactual() -> None:
    """Prove changing latent demand on stock/boundary days never alters operational outputs."""
    sim_a = run_simulation()

    causes_present = {e["cause"] for e in sim_a.stockout_events}
    assert {
        "demand_spike",
        "supplier_delay",
        "depot_shortage",
        "expiry_writeoff",
        "under_order",
    }.issubset(causes_present)

    gt_a = sim_a.ground_truth_df
    start_d = sim_a.history_start_date
    overrides: dict[tuple[str, str, int], int] = {}
    for row in gt_a.itertuples(index=False):
        if row.was_stockout:
            idx = (date.fromisoformat(row.date) - start_d).days
            overrides[(row.facility_id, row.medicine_id, idx)] = int(row.latent_true_demand) + 50

    assert len(overrides) > 0
    sim_b = run_simulation(latent_demand_overrides=overrides)

    assert sim_b.ground_truth_df["latent_true_demand"].sum() > gt_a["latent_true_demand"].sum()
    assert (
        sim_b.ground_truth_df["simulated_unmet_units"].sum()
        > gt_a["simulated_unmet_units"].sum()
    )

    sim_b_corrupted = SimulationResult(
        simulator_version=sim_b.simulator_version,
        catalog_version=sim_b.catalog_version,
        snapshot_date=sim_b.snapshot_date,
        history_start_date=sim_b.history_start_date,
        history_end_date=sim_b.history_end_date,
        history_days=sim_b.history_days,
        seed=sim_b.seed,
        facilities=sim_b.facilities,
        suppliers=sim_b.suppliers,
        medicines=sim_b.medicines,
        inventory_batches=sim_b.inventory_batches,
        daily_consumption=sim_b.daily_consumption,
        stockout_events=sim_b.stockout_events,
        purchase_orders=sim_b.purchase_orders,
        stock_transfers=sim_b.stock_transfers,
        procurement_draft_items=sim_b.procurement_draft_items,
        activity_logs=sim_b.activity_logs,
        ground_truth_df=sim_b.ground_truth_df.iloc[0:0],
        initial_physical_stock_total=sim_b.initial_physical_stock_total,
    )

    assert sim_a.records_by_table() == sim_b_corrupted.records_by_table()
    assert compute_simulation_fingerprint(sim_a) == compute_simulation_fingerprint(sim_b_corrupted)
    assert compute_simulation_tables_fingerprint(sim_a) == compute_simulation_tables_fingerprint(
        sim_b_corrupted
    )


def test_deterministic_fingerprints_db_parity_and_tamper_sensitivity(db_session: Session) -> None:
    """Verify deterministic repeats, in-memory vs SQLite DB fingerprint parity, and tamper detection."""
    sim1 = run_simulation()
    sim2 = run_simulation()
    assert compute_simulation_fingerprint(sim1) == compute_simulation_fingerprint(sim2)
    assert compute_simulation_tables_fingerprint(sim1) == compute_simulation_tables_fingerprint(
        sim2
    )

    _persist_simulation_to_disposable_db(db_session, sim1)
    db_fp = compute_operational_db_fingerprint(db_session)
    sim_tables_fp = compute_simulation_tables_fingerprint(sim1)
    assert db_fp == sim_tables_fp

    first_event = db_session.query(StockoutEvent).order_by(StockoutEvent.id).first()
    assert first_event is not None
    original_cause = first_event.cause
    first_event.cause = "insufficient_evidence" if original_cause != "insufficient_evidence" else "under_order"
    db_session.commit()

    tampered_fp = compute_operational_db_fingerprint(db_session)
    assert tampered_fp != db_fp


def test_deterministic_under_order_draft_selection_unsorted() -> None:
    """Verify under_order draft attribution selects deterministically by (updated_at, id)."""
    med = MEDICINES[2]  # sal
    event_day = date(2026, 6, 15)

    older_under_draft = ProcurementDraftRecord(
        id=10,
        facility_id="phc-02",
        medicine_id="sal",
        source_facility_id="depot-01",
        action_type="redistribution",
        recommended_units=150,
        draft_units=25,
        status="submitted",
        updated_at=_ts(event_day - timedelta(days=5), 9),
    )
    newer_under_draft = ProcurementDraftRecord(
        id=5,
        facility_id="phc-02",
        medicine_id="sal",
        source_facility_id="depot-01",
        action_type="redistribution",
        recommended_units=180,
        draft_units=40,
        status="submitted",
        updated_at=_ts(event_day - timedelta(days=2), 14),
    )

    # Deliberately unsorted: newer draft placed before older draft; newer updated_at must win
    cause_unsorted, notes_unsorted = attribute_stockout_cause(
        facility_id="phc-02",
        medicine_id="sal",
        event_date=event_day,
        daily_history=[],
        batches=[],
        purchase_orders=[],
        stock_transfers=[],
        procurement_drafts=[newer_under_draft, older_under_draft],
        medicine=med,
        expected_lead_time_days=6,
        transit_days_from_depot=1,
    )
    assert cause_unsorted == "under_order"
    assert "40 units below documented requirement 180" in notes_unsorted

    # Same updated_at timestamp: higher id must break the tie regardless of input order
    tie_ts = _ts(event_day - timedelta(days=2), 16)
    tie_low_id = ProcurementDraftRecord(
        id=21,
        facility_id="phc-02",
        medicine_id="sal",
        source_facility_id="depot-01",
        action_type="redistribution",
        recommended_units=160,
        draft_units=30,
        status="submitted",
        updated_at=tie_ts,
    )
    tie_high_id = ProcurementDraftRecord(
        id=22,
        facility_id="phc-02",
        medicine_id="sal",
        source_facility_id="depot-01",
        action_type="redistribution",
        recommended_units=190,
        draft_units=45,
        status="submitted",
        updated_at=tie_ts,
    )
    cause_tie, notes_tie = attribute_stockout_cause(
        facility_id="phc-02",
        medicine_id="sal",
        event_date=event_day,
        daily_history=[],
        batches=[],
        purchase_orders=[],
        stock_transfers=[],
        procurement_drafts=[tie_high_id, tie_low_id],
        medicine=med,
        expected_lead_time_days=6,
        transit_days_from_depot=1,
    )
    assert cause_tie == "under_order"
    assert "45 units below documented requirement 190" in notes_tie


def test_ground_truth_isolation_in_orm_modules_and_signatures() -> None:
    """Verify operational ORM, core/db modules, helper signatures, and AST exclude ground truth and scheduled PO dates."""
    daily_cols = {col.key for col in sa_inspect(DailyConsumption).columns}
    assert "latent_true_demand" not in daily_cols
    assert "simulated_unmet_units" not in daily_cols
    assert not hasattr(DailyConsumption, "latent_true_demand")
    assert not hasattr(DailyConsumption, "simulated_unmet_units")

    # Verify operational helper parameter signatures exclude ground-truth, latent, and scheduled fields
    operational_helpers = (
        attribute_stockout_cause,
        estimate_operational_unmet_units,
        build_snapshot_procurement_drafts,
        outstanding_po_quantity,
        complete_transfer,
        can_reserve_batch_for_transfer,
        is_uncensored_observation,
    )
    forbidden_param_tokens = ("latent", "ground_truth", "simulated_unmet", "scheduled_delivery")
    forbidden_ast_symbols = {
        "scheduled_delivery_date",
        "ground_truth_df",
        "ground_truth_rows",
        "synthetic_ground_truth",
        "latent_true_demand",
        "latent_matrix",
        "simulated_unmet_units",
    }
    for helper in operational_helpers:
        params = set(inspect.signature(helper).parameters.keys())
        assert not any(token in p for p in params for token in forbidden_param_tokens), (
            f"Forbidden parameter in {helper.__name__}: {params}"
        )
        source = textwrap.dedent(inspect.getsource(helper))
        assert "scheduled_delivery_date" not in source, (
            f"scheduled_delivery_date referenced in {helper.__name__}"
        )
        tree = ast.parse(source)
        referenced = {
            node.id if isinstance(node, ast.Name) else node.attr
            for node in ast.walk(tree)
            if isinstance(node, (ast.Name, ast.Attribute))
        }
        assert forbidden_ast_symbols.isdisjoint(referenced), (
            f"Forbidden symbol(s) in {helper.__name__}: {forbidden_ast_symbols & referenced}"
        )

    # Scan all operational Python files in app/main.py, app/db, app/core, app/api, app/services, and app/schemas
    files_to_scan = [
        BACKEND_DIR / "app" / "main.py",
        *(BACKEND_DIR / "app" / "db").rglob("*.py"),
        *(BACKEND_DIR / "app" / "core").rglob("*.py"),
        *(BACKEND_DIR / "app" / "api").rglob("*.py"),
        *(BACKEND_DIR / "app" / "services").rglob("*.py"),
        *(BACKEND_DIR / "app" / "schemas").rglob("*.py"),
    ]
    forbidden_operational_tokens = (
        "synthetic_ground_truth",
        "latent_true_demand",
        "simulated_unmet_units",
        "ground_truth_df",
        "scheduled_delivery_date",
        "app.data_gen.pipeline",
    )
    for path in files_to_scan:
        content = path.read_text(encoding="utf-8")
        for token in forbidden_operational_tokens:
            assert token not in content, f"Forbidden reference {token!r} found in {path}"
