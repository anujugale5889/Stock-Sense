"""Comprehensive backend API tests for Sprint completion (disposable SQLite only)."""

from collections.abc import Generator
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.db.models import (
    DailyConsumption,
    Facility,
    InventoryBatch,
    InventoryTransaction,
    Medicine,
    ProcurementDraftItem,
    StockTransfer,
    StockoutEvent,
)
from app.db.session import create_db_engine, get_db
from app.main import create_app
from app.schemas.expiry import ExpiryIntelligenceResponse, ReviewBatchResponse
from app.schemas.forecast import ConsumptionSeriesResponse, ForecastResponse
from app.schemas.inventory import (
    BatchListResponse,
    InventoryTransactionListResponse,
    MedicineDetailResponse,
    MedicineListResponse,
    ReceiveStockResponse,
)
from app.schemas.procurement import (
    ProcurementDraftListResponse,
    ProcurementDraftOut,
    ProcurementRecommendationsResponse,
    PurchaseOrderListResponse,
    RedistributionRecommendationsResponse,
    StockTransferListResponse,
    StockTransferOut,
    SubmitDraftsResponse,
)
from app.schemas.reports import (
    ActivityLogListResponse,
    ReportSummaryResponse,
    SettingsInfoResponse,
)
from app.schemas.stockouts import StockoutIntelligenceResponse
from tests.conftest import asgi_get, asgi_request

FORBIDDEN_RESPONSE_KEYS = (
    "latent",
    "ground_truth",
    "simulated_unmet",
    "scheduled_delivery",
)


def _assert_no_forbidden_keys(payload: Any) -> None:
    if isinstance(payload, dict):
        for key, value in payload.items():
            lowered = str(key).lower()
            for token in FORBIDDEN_RESPONSE_KEYS:
                assert token not in lowered, f"Forbidden key {key!r} exposed in API response"
            _assert_no_forbidden_keys(value)
    elif isinstance(payload, list):
        for item in payload:
            _assert_no_forbidden_keys(item)


def test_route_precedence_and_method_not_allowed(
    seeded_api_env: tuple[FastAPI, str, Path, sessionmaker[Session]],
) -> None:
    """Static paths registered before dynamic paths must return 405 on GET, never 404/422."""
    app, _db_url, _db_path, _factory = seeded_api_env

    status_recv, _, _ = asgi_get(app, "/api/inventory/receive")
    assert status_recv == 405

    status_sub, _, _ = asgi_get(app, "/api/procurement/drafts/submit")
    assert status_sub == 405

    status_rec, _, _ = asgi_get(app, "/api/transfers/recommend")
    assert status_rec == 405

    # Unknown medicine ID still hits dynamic route cleanly with 404
    status_missing, _, body_missing = asgi_get(app, "/api/inventory/med-does-not-exist")
    assert status_missing == 404
    assert body_missing["code"] == "medicine_not_found"


def test_inventory_batches_receive_ledger_and_readonly_enforced(
    seeded_api_env: tuple[FastAPI, str, Path, sessionmaker[Session]],
) -> None:
    """Verify inventory listing, FEFO batches, ledger-backed receive without mutating DailyConsumption, and RO mode 403."""
    app, db_url, _db_path, factory = seeded_api_env

    # GET /api/inventory with filters
    st_inv, _, body_inv = asgi_get(app, "/api/inventory", {"search": "amoxicillin"})
    assert st_inv == 200
    _assert_no_forbidden_keys(body_inv)
    inv_resp = MedicineListResponse.model_validate(body_inv)
    assert inv_resp.total >= 1

    # GET /api/batches ordered FEFO
    st_b, _, body_b = asgi_get(app, "/api/batches", {"medicine_id": "amx", "limit": 20})
    assert st_b == 200
    _assert_no_forbidden_keys(body_b)
    b_resp = BatchListResponse.model_validate(body_b)
    assert b_resp.total >= 1

    # GET /api/inventory/{medicine_id}
    st_det, _, body_det = asgi_get(app, "/api/inventory/amx")
    assert st_det == 200
    det_resp = MedicineDetailResponse.model_validate(body_det)
    assert det_resp.medicine.id == "amx"

    # Snapshot baseline DailyConsumption count before POST receive
    with factory() as sess:
        daily_before = sess.scalars(
            select(DailyConsumption).where(
                DailyConsumption.facility_id == "phc-01",
                DailyConsumption.medicine_id == "amx",
            )
        ).all()
        daily_sum_before = sum(r.receipts for r in daily_before)
        daily_count_before = len(daily_before)

    # POST /api/inventory/receive -> creates InventoryBatch + InventoryTransaction, preserves DailyConsumption
    st_post, _, body_post = asgi_request(
        app,
        "POST",
        "/api/inventory/receive",
        json_body={
            "facility_id": "phc-01",
            "medicine_id": "amx",
            "batch_number": "TEST-RECV-001",
            "expiry_date": "2027-06-30",
            "units": 240,
            "received_date": "2026-06-26",
            "reference_code": "GRN-TEST-01",
            "notes": "Verified cold-chain delivery",
            "recorded_by": "QA Operator",
        },
    )
    assert st_post == 201
    _assert_no_forbidden_keys(body_post)
    recv_resp = ReceiveStockResponse.model_validate(body_post)
    assert recv_resp.batch.quantity_on_hand == 240
    assert recv_resp.transaction.transaction_type == "receipt"
    assert recv_resp.transaction.batch_quantity_before == 0
    assert recv_resp.transaction.batch_quantity_after == 240

    # Receive again against existing batch_id
    st_post2, _, body_post2 = asgi_request(
        app,
        "POST",
        "/api/inventory/receive",
        json_body={
            "batch_id": recv_resp.batch.id,
            "units": 60,
            "received_date": "2026-06-26",
            "recorded_by": "QA Operator",
        },
    )
    assert st_post2 == 201
    recv_resp2 = ReceiveStockResponse.model_validate(body_post2)
    assert recv_resp2.batch.quantity_on_hand == 300
    assert recv_resp2.transaction.batch_quantity_before == 240
    assert recv_resp2.transaction.batch_quantity_after == 300

    # Verify DailyConsumption remained 100% immutable!
    with factory() as sess:
        daily_after = sess.scalars(
            select(DailyConsumption).where(
                DailyConsumption.facility_id == "phc-01",
                DailyConsumption.medicine_id == "amx",
            )
        ).all()
        assert len(daily_after) == daily_count_before
        assert sum(r.receipts for r in daily_after) == daily_sum_before
        tx_rows = sess.scalars(select(InventoryTransaction)).all()
        assert len(tx_rows) == 2

    # GET /api/inventory/transactions
    st_tx, _, body_tx = asgi_get(app, "/api/inventory/transactions", {"medicine_id": "amx"})
    assert st_tx == 200
    tx_list = InventoryTransactionListResponse.model_validate(body_tx)
    assert tx_list.total == 2

    # Enforce SQLite driver-level read-only rejection (403 database_read_only)
    ro_engine = create_db_engine(db_url, read_only=True)
    ro_factory = sessionmaker(bind=ro_engine, autoflush=False, autocommit=False, expire_on_commit=False)
    ro_app = create_app()

    def _override_ro_db() -> Generator[Session, None, None]:
        sess = ro_factory()
        try:
            yield sess
        finally:
            sess.close()

    ro_app.dependency_overrides[get_db] = _override_ro_db
    try:
        st_ro_get, _, _ = asgi_get(ro_app, "/api/inventory")
        assert st_ro_get == 200

        st_ro_write, _, body_ro_write = asgi_request(
            ro_app,
            "POST",
            "/api/inventory/receive",
            json_body={
                "facility_id": "phc-01",
                "medicine_id": "amx",
                "batch_number": "BLOCKED-RO",
                "expiry_date": "2027-06-30",
                "units": 10,
                "recorded_by": "QA Operator",
            },
        )
        assert st_ro_write == 403
        assert body_ro_write["code"] == "database_read_only"
    finally:
        ro_app.dependency_overrides.clear()
        ro_engine.dispose()


def test_forecast_heuristic_disclaimers_staleness_and_insufficient_evidence(
    seeded_api_env: tuple[FastAPI, str, Path, sessionmaker[Session]],
) -> None:
    """Verify operational baseline forecast disclaimers, stale snapshot notice, and <3 obs insufficient_evidence."""
    app, _db_url, _db_path, factory = seeded_api_env

    st_cons, _, body_cons = asgi_get(
        app,
        "/api/consumption",
        {"facility_id": "phc-01", "medicine_id": "amx", "days": 30},
    )
    assert st_cons == 200
    _assert_no_forbidden_keys(body_cons)
    cons = ConsumptionSeriesResponse.model_validate(body_cons)
    assert cons.total > 0

    st_fc, _, body_fc = asgi_get(
        app,
        "/api/forecast",
        {"facility_id": "phc-01", "medicine_id": "amx", "history_days": 30, "horizon_days": 7},
    )
    assert st_fc == 200
    _assert_no_forbidden_keys(body_fc)
    fc = ForecastResponse.model_validate(body_fc)
    assert fc.methodology == "operational_baseline_estimate"
    assert fc.accuracy_evaluated is False
    assert fc.latest_daily_date == settings.snapshot_date
    assert "uncensored" in fc.residual_censoring_note.lower()
    if fc.current_calendar_date > settings.snapshot_date:
        assert fc.is_stale_snapshot is True
        assert fc.stale_warning is not None
    if fc.eligible_observation_days >= 3:
        assert fc.status == "baseline_ready"
        assert len(fc.forecast_series) == 7

    # Force all 28 trailing baseline days for phc-04 met to be stockout-overlapping (<3 eligible obs)
    with factory() as sess:
        sess.add(
            StockoutEvent(
                facility_id="phc-04",
                medicine_id="met",
                start_date=settings.snapshot_date - timedelta(days=27),
                end_date=settings.snapshot_date,
                stockout_days=28,
                cause="under_order",
                notes="Synthetic test coverage exclusion",
            )
        )
        sess.commit()

    st_low, _, body_low = asgi_get(
        app,
        "/api/forecast",
        {"facility_id": "phc-04", "medicine_id": "met", "history_days": 7, "horizon_days": 7},
    )
    assert st_low == 200
    low_fc = ForecastResponse.model_validate(body_low)
    assert low_fc.status == "insufficient_evidence"
    assert low_fc.baseline_daily_rate is None
    assert low_fc.projected_total is None


def test_stockouts_and_expiry_review_workflow(
    seeded_api_env: tuple[FastAPI, str, Path, sessionmaker[Session]],
) -> None:
    """Verify stockouts watchlist/events and expiry FEFO review preserves batch quantity."""
    app, _db_url, _db_path, factory = seeded_api_env

    with factory() as sess:
        if sess.scalar(select(StockoutEvent)) is None:
            sess.add(
                StockoutEvent(
                    facility_id="phc-01",
                    medicine_id="amx",
                    start_date=settings.snapshot_date - timedelta(days=2),
                    end_date=None,
                    stockout_days=3,
                    estimated_unmet_units=120,
                    cause="supplier_delay",
                    notes="Seeded event for 45-day test fixture",
                )
            )
            sess.commit()

    st_so, _, body_so = asgi_get(app, "/api/stockouts")
    assert st_so == 200
    _assert_no_forbidden_keys(body_so)
    so = StockoutIntelligenceResponse.model_validate(body_so)
    assert so.watchlist_total > 0
    assert so.events_total > 0

    st_ex, _, body_ex = asgi_get(app, "/api/expiry", {"window_days": 180})
    assert st_ex == 200
    _assert_no_forbidden_keys(body_ex)
    ex = ExpiryIntelligenceResponse.model_validate(body_ex)
    assert ex.total >= 1

    target_batch = ex.items[0]
    st_rev, _, body_rev = asgi_request(
        app,
        "POST",
        f"/api/expiry/batches/{target_batch.id}/review",
        json_body={"reviewed_by": "QA Pharmacist", "notes": "Inspected physical carton"},
    )
    assert st_rev == 200
    rev = ReviewBatchResponse.model_validate(body_rev)
    assert rev.batch.reviewed_at is not None
    # Review must never alter physical or reserved stock
    assert rev.batch.quantity_on_hand == target_batch.quantity_on_hand
    assert rev.batch.quantity_reserved == target_batch.quantity_reserved


def test_procurement_drafts_explicit_submit_and_purchase_orders(
    seeded_api_env: tuple[FastAPI, str, Path, sessionmaker[Session]],
) -> None:
    """Verify recommendations, draft CRUD, explicit confirm_submit=True gate, and POs exclude scheduled_delivery_date."""
    app, _db_url, _db_path, factory = seeded_api_env

    st_rec, _, body_rec = asgi_get(app, "/api/procurement/recommendations")
    assert st_rec == 200
    _assert_no_forbidden_keys(body_rec)
    recs = ProcurementRecommendationsResponse.model_validate(body_rec)
    assert recs.total >= 1

    # Purchase orders omit scheduled_delivery_date
    st_po, _, body_po = asgi_get(app, "/api/purchase-orders")
    assert st_po == 200
    _assert_no_forbidden_keys(body_po)
    PurchaseOrderListResponse.model_validate(body_po)

    # Pick an open recommendation without an existing active draft (or test duplicate guard + free pair)
    target_rec = next((r for r in recs.items if r.existing_draft_id is None), None)
    if target_rec is not None:
        draft_fac_id = target_rec.facility_id
        draft_med_id = target_rec.medicine_id
        draft_units_val = target_rec.recommended_units + 50
        draft_action = target_rec.action_type
        draft_src = target_rec.source_facility_id
    else:
        # All recommended pairs already have open drafts; pick an unused non-recommended PHC pair cleanly
        with factory() as sess:
            open_pairs = {
                (d.facility_id, d.medicine_id)
                for d in sess.scalars(select(ProcurementDraftItem).where(ProcurementDraftItem.status == "draft")).all()
            }
        all_pairs = [(f, m) for f in ("phc-01", "phc-02", "phc-03", "phc-04") for m in ("amx", "met", "sal", "ato", "par", "ins")]
        draft_fac_id, draft_med_id = next(p for p in all_pairs if p not in open_pairs)
        draft_units_val = 250
        draft_action = "purchase"
        draft_src = None

    st_create, _, body_create = asgi_request(
        app,
        "POST",
        "/api/procurement/drafts",
        json_body={
            "facility_id": draft_fac_id,
            "medicine_id": draft_med_id,
            "draft_units": draft_units_val,
            "action_type": draft_action,
            "source_facility_id": draft_src,
        },
    )
    assert st_create == 201
    created = ProcurementDraftOut.model_validate(body_create)
    assert created.status == "draft"
    assert created.draft_units == draft_units_val

    st_patch, _, body_patch = asgi_request(
        app,
        "PATCH",
        f"/api/procurement/drafts/{created.id}",
        json_body={"draft_units": 333},
    )
    assert st_patch == 200
    patched = ProcurementDraftOut.model_validate(body_patch)
    assert patched.draft_units == 333

    # Refuse submit without confirm_submit=True
    st_bad_sub, _, _ = asgi_request(
        app,
        "POST",
        "/api/procurement/drafts/submit",
        json_body={
            "draft_ids": [created.id],
            "authorised_by": "QA Reviewer",
            "confirm_submit": False,
        },
    )
    assert st_bad_sub == 422

    # Valid explicit submit
    st_ok_sub, _, body_ok_sub = asgi_request(
        app,
        "POST",
        "/api/procurement/drafts/submit",
        json_body={
            "draft_ids": [created.id],
            "authorised_by": "QA Reviewer",
            "confirm_submit": True,
        },
    )
    assert st_ok_sub == 200
    sub_resp = SubmitDraftsResponse.model_validate(body_ok_sub)
    assert sub_resp.submitted_count == 1

    # Submitting again returns 409 conflict
    st_dup_sub, _, _ = asgi_request(
        app,
        "POST",
        "/api/procurement/drafts/submit",
        json_body={
            "draft_ids": [created.id],
            "authorised_by": "QA Reviewer",
            "confirm_submit": True,
        },
    )
    assert st_dup_sub == 409

    # Create + discard draft on same freed pair (after prior draft was submitted)
    st_c2, _, b_c2 = asgi_request(
        app,
        "POST",
        "/api/procurement/drafts",
        json_body={
            "facility_id": draft_fac_id,
            "medicine_id": draft_med_id,
            "draft_units": 120,
        },
    )
    assert st_c2 == 201
    c2_id = ProcurementDraftOut.model_validate(b_c2).id
    st_del, _, b_del = asgi_request(app, "DELETE", f"/api/procurement/drafts/{c2_id}")
    assert st_del == 200
    assert ProcurementDraftOut.model_validate(b_del).status == "discarded"

    st_list, _, body_list = asgi_get(app, "/api/procurement/drafts")
    assert st_list == 200
    ProcurementDraftListResponse.model_validate(body_list)


def test_redistribution_recommendations_and_explicit_authorise_reject(
    seeded_api_env: tuple[FastAPI, str, Path, sessionmaker[Session]],
) -> None:
    """Verify redistribution safety stock enforcement, authorise batch reservation, and reject cleanly."""
    app, _db_url, _db_path, factory = seeded_api_env

    st_rec, _, body_rec = asgi_get(app, "/api/redistribution/recommendations")
    assert st_rec == 200
    _assert_no_forbidden_keys(body_rec)
    recs = RedistributionRecommendationsResponse.model_validate(body_rec)

    st_tr, _, body_tr = asgi_get(app, "/api/transfers")
    assert st_tr == 200
    StockTransferListResponse.model_validate(body_tr)

    # Guarantee an eligible surplus scenario in disposable DB if none currently triggered
    with factory() as sess:
        depot = sess.scalar(select(Facility).where(Facility.facility_type == "district_depot"))
        phc = sess.scalar(select(Facility).where(Facility.id == "phc-01"))
        assert depot is not None and phc is not None
        donor_batch = InventoryBatch(
            facility_id=depot.id,
            medicine_id="amx",
            batch_number="DEPOT-SURPLUS-99",
            quantity_on_hand=800,
            quantity_reserved=0,
            expiry_date=settings.snapshot_date + timedelta(days=120),
            received_date=settings.snapshot_date,
            status="active",
        )
        sess.add(donor_batch)
        sess.commit()

    # Excessive transfer request violating safety buffer fails with 422
    st_over, _, _ = asgi_request(
        app,
        "POST",
        "/api/transfers/recommend",
        json_body={
            "source_facility_id": "depot-01",
            "target_facility_id": "phc-01",
            "medicine_id": "amx",
            "quantity": 99999,
            "requested_by": "QA Coordinator",
        },
    )
    assert st_over == 422

    # Valid recommended transfer -> authorise -> verify quantity_reserved increments
    st_create, _, body_create = asgi_request(
        app,
        "POST",
        "/api/transfers/recommend",
        json_body={
            "source_facility_id": "depot-01",
            "target_facility_id": "phc-01",
            "medicine_id": "amx",
            "quantity": 100,
            "requested_by": "QA Coordinator",
        },
    )
    assert st_create == 201
    created_tr = StockTransferOut.model_validate(body_create)
    assert created_tr.status == "recommended"

    # Authorise requires confirm=True
    st_bad_auth, _, _ = asgi_request(
        app,
        "POST",
        f"/api/transfers/{created_tr.id}/authorise",
        json_body={"authorised_by": "QA Approver", "confirm": False},
    )
    assert st_bad_auth == 422

    st_auth, _, body_auth = asgi_request(
        app,
        "POST",
        f"/api/transfers/{created_tr.id}/authorise",
        json_body={"authorised_by": "QA Approver", "confirm": True},
    )
    assert st_auth == 200
    auth_tr = StockTransferOut.model_validate(body_auth)
    assert auth_tr.status == "authorised"
    assert auth_tr.source_batch_id is not None

    with factory() as sess:
        reserved_batch = sess.get(InventoryBatch, auth_tr.source_batch_id)
        assert reserved_batch is not None
        assert reserved_batch.quantity_reserved >= 100

    # Create a second recommended transfer and reject it cleanly
    st_create2, _, body_c2 = asgi_request(
        app,
        "POST",
        "/api/transfers/recommend",
        json_body={
            "source_facility_id": "depot-01",
            "target_facility_id": "phc-02",
            "medicine_id": "amx",
            "quantity": 50,
            "requested_by": "QA Coordinator",
        },
    )
    assert st_create2 == 201
    c2_id = StockTransferOut.model_validate(body_c2).id
    st_rej, _, body_rej = asgi_request(
        app,
        "POST",
        f"/api/transfers/{c2_id}/reject",
        json_body={"authorised_by": "QA Approver", "confirm": True, "notes": "Hold for audit"},
    )
    assert st_rej == 200
    assert StockTransferOut.model_validate(body_rej).status == "rejected"


def test_reports_csv_formula_protection_activity_and_settings_info(
    seeded_api_env: tuple[FastAPI, str, Path, sessionmaker[Session]],
) -> None:
    """Verify activity log, report summary, CSV export formula-injection neutralization, and non-secret settings."""
    app, _db_url, _db_path, factory = seeded_api_env

    # Inject a formula-prefixed activity log title to verify CSV sanitization
    with factory() as sess:
        from app.db.models import ActivityLog

        sess.add(
            ActivityLog(
                event_type="manual_note",
                title="=CMD('calc')",
                detail="+1+1",
                facility_id="phc-01",
                medicine_id="amx",
            )
        )
        sess.commit()

    st_act, _, body_act = asgi_get(app, "/api/activity")
    assert st_act == 200
    ActivityLogListResponse.model_validate(body_act)

    st_sum, _, body_sum = asgi_get(app, "/api/reports/summary", {"kind": "inventory_snapshot"})
    assert st_sum == 200
    _assert_no_forbidden_keys(body_sum)
    ReportSummaryResponse.model_validate(body_sum)

    st_csv, hdr_csv, raw_csv = asgi_request(
        app,
        "GET",
        "/api/reports/export",
        query_params={"kind": "activity_log"},
        parse_json=False,
    )
    assert st_csv == 200
    assert "text/csv" in hdr_csv.get("content-type", "")
    assert "attachment;" in hdr_csv.get("content-disposition", "")
    assert "'=CMD('calc')" in raw_csv
    assert "'+1+1" in raw_csv

    st_set, _, body_set = asgi_get(app, "/api/settings/info")
    assert st_set == 200
    _assert_no_forbidden_keys(body_set)
    info = SettingsInfoResponse.model_validate(body_set)
    assert info.snapshot_date == settings.snapshot_date
    dumped = body_set if isinstance(body_set, dict) else {}
    assert "database_url" not in dumped
    assert "ground_truth" not in str(dumped).lower()


def test_improved_intelligence_horizon_fefo_shortage_procurement_and_redistribution(
    seeded_api_env: tuple[FastAPI, str, Path, sessionmaker[Session]],
) -> None:
    """Verify 90d forecast support, usable-first FEFO, supply-aware shortage risk, and non-double-counted depot/donor allocation."""
    app, _db_url, _db_path, factory = seeded_api_env

    # 1. Demand forecast supports 90-day history & 90-day horizon with historical comparison & baseline label
    st_90, _, body_90 = asgi_get(
        app,
        "/api/forecast",
        {"facility_id": "phc-01", "medicine_id": "amx", "history_days": 90, "horizon_days": 90},
    )
    assert st_90 == 200
    fc_90 = ForecastResponse.model_validate(body_90)
    assert fc_90.methodology == "operational_baseline_estimate"
    assert fc_90.accuracy_evaluated is False
    if fc_90.status == "baseline_ready":
        assert len(fc_90.forecast_series) == 90
        assert any("Historical comparison (90d window):" in item for item in fc_90.limitations)

    # 2. FEFO ranks usable active batches ahead of zero-usable expired/quarantined lots
    with factory() as sess:
        sess.add_all(
            [
                InventoryBatch(
                    facility_id="phc-01",
                    medicine_id="ins",
                    batch_number="EXP-001",
                    quantity_on_hand=90,
                    quantity_reserved=0,
                    expiry_date=settings.snapshot_date - timedelta(days=5),
                    received_date=settings.snapshot_date - timedelta(days=60),
                    status="expired",
                ),
                InventoryBatch(
                    facility_id="phc-01",
                    medicine_id="ins",
                    batch_number="QUAR-001",
                    quantity_on_hand=70,
                    quantity_reserved=0,
                    expiry_date=settings.snapshot_date + timedelta(days=20),
                    received_date=settings.snapshot_date - timedelta(days=30),
                    quarantined_at=settings.snapshot_date,
                    status="quarantined",
                ),
                InventoryBatch(
                    facility_id="phc-01",
                    medicine_id="ins",
                    batch_number="FEFO-USABLE-01",
                    quantity_on_hand=60,
                    quantity_reserved=0,
                    expiry_date=settings.snapshot_date + timedelta(days=25),
                    received_date=settings.snapshot_date - timedelta(days=20),
                    status="active",
                ),
            ]
        )
        sess.commit()

    st_exp, _, body_exp = asgi_get(app, "/api/expiry", {"medicine_id": "ins", "window_days": 90})
    assert st_exp == 200
    ex = ExpiryIntelligenceResponse.model_validate(body_exp)
    assert ex.items[0].usable_quantity > 0
    for row in ex.items:
        if row.cohort in ("expired", "quarantined"):
            assert row.usable_quantity == 0
            assert row.fefo_priority_rank > ex.items[0].fefo_priority_rank

    # 3. Stockout intelligence classifies open stockouts Critical even with <3 eligible obs days,
    #    and elevates/mitigates low on-hand stock with confirmed incoming transfers + explains lead time.
    with factory() as sess:
        sess.add(
            StockoutEvent(
                facility_id="phc-04",
                medicine_id="met",
                start_date=settings.snapshot_date - timedelta(days=27),
                end_date=None,
                stockout_days=28,
                cause="under_order",
                notes="Ongoing outage with <3 clean obs days",
            )
        )
        # Put phc-02 ato on low usable stock mitigated by large authorised incoming transfer
        for b in sess.scalars(
            select(InventoryBatch).where(
                InventoryBatch.facility_id == "phc-02",
                InventoryBatch.medicine_id == "ato",
            )
        ).all():
            b.quantity_on_hand = 0
            b.status = "depleted"
        sess.add(
            InventoryBatch(
                facility_id="phc-02",
                medicine_id="ato",
                batch_number="LOW-MITIGATED",
                quantity_on_hand=40,
                quantity_reserved=0,
                expiry_date=settings.snapshot_date + timedelta(days=150),
                received_date=settings.snapshot_date,
                status="active",
            )
        )
        sess.add(
            StockTransfer(
                source_facility_id="depot-01",
                target_facility_id="phc-02",
                medicine_id="ato",
                quantity=500,
                status="authorised",
                request_group_id="REQ-MIT-01",
                requested_at=datetime.combine(
                    settings.snapshot_date - timedelta(days=1), datetime.min.time()
                ),
                authorised_at=datetime.combine(
                    settings.snapshot_date - timedelta(days=1), datetime.min.time()
                ),
                dispatched_at=datetime.combine(
                    settings.snapshot_date, datetime.min.time()
                ),
            )
        )
        sess.commit()

    st_so, _, body_so = asgi_get(app, "/api/stockouts")
    assert st_so == 200
    so = StockoutIntelligenceResponse.model_validate(body_so)
    phc4_met = next(w for w in so.watchlist if w.facility_id == "phc-04" and w.medicine_id == "met")
    assert phc4_met.risk_tier == "Critical"
    assert "supplier lead time" in phc4_met.explanation
    phc2_ato = next(w for w in so.watchlist if w.facility_id == "phc-02" and w.medicine_id == "ato")
    assert phc2_ato.risk_tier == "High"
    assert "partially mitigated" in phc2_ato.explanation

    # 4 & 5. Depot finite surplus must not be double-allocated across two needy PHCs (both procurement & redistribution)
    with factory() as sess:
        for fac_id in ("depot-01", "phc-01", "phc-02", "phc-03", "phc-04"):
            for b in sess.scalars(
                select(InventoryBatch).where(
                    InventoryBatch.facility_id == fac_id,
                    InventoryBatch.medicine_id == "sal",
                )
            ).all():
                b.quantity_on_hand = 0
                b.quantity_reserved = 0
                b.status = "depleted"
        # Small depot pool of 350 units while phc-01 and phc-02 both hold 0 usable stock
        sess.add(
            InventoryBatch(
                facility_id="depot-01",
                medicine_id="sal",
                batch_number="DEPOT-FINITE-SAL",
                quantity_on_hand=350,
                quantity_reserved=0,
                expiry_date=settings.snapshot_date + timedelta(days=120),
                received_date=settings.snapshot_date,
                status="active",
            )
        )
        sess.commit()

    st_proc, _, body_proc = asgi_get(app, "/api/procurement/recommendations")
    assert st_proc == 200
    proc = ProcurementRecommendationsResponse.model_validate(body_proc)
    sal_proc = [r for r in proc.items if r.medicine_id == "sal"]
    sal_depot_allocated = sum(
        r.recommended_units for r in sal_proc if r.action_type == "redistribution"
    )
    assert sal_depot_allocated <= 350

    st_red, _, body_red = asgi_get(app, "/api/redistribution/recommendations")
    assert st_red == 200
    red = RedistributionRecommendationsResponse.model_validate(body_red)
    sal_red_total = sum(
        r.recommended_units for r in red.items if r.medicine_id == "sal" and r.source_facility_id == "depot-01"
    )
    assert sal_red_total <= 350
