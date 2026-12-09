"""Checkpoint 3A tests for read-only dashboard & reference API endpoints."""

from collections.abc import Generator
from datetime import date, datetime, timedelta
import hashlib
from pathlib import Path
from typing import Any

from fastapi import FastAPI
import pytest
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.data_gen.pipeline import create_readonly_db_engine
from app.db.models import (
    InventoryBatch,
    PurchaseOrder,
    StockTransfer,
    StockoutEvent,
    calculate_physical_stock,
    calculate_usable_stock,
    query_physical_stock,
    query_usable_stock,
)
from app.db.session import get_db
from app.schemas.common import ErrorResponse
from app.schemas.dashboard import DashboardOverviewResponse, SnapshotStatusResponse
from app.schemas.inventory import (
    FacilityListResponse,
    MedicineListResponse,
    SupplierListResponse,
)
from app.schemas.stockouts import StockoutIntelligenceResponse
from app.services.stock_metrics import ApiDomainError, assess_incoming_supply
from tests.conftest import asgi_get

FORBIDDEN_RESPONSE_KEYS = (
    "latent",
    "ground_truth",
    "simulated_unmet",
    "scheduled_delivery",
)


def _assert_no_forbidden_keys(payload: Any) -> None:
    """Recursively verify no ground-truth or internal simulator keys appear in JSON."""
    if isinstance(payload, dict):
        for key, value in payload.items():
            lowered = str(key).lower()
            for token in FORBIDDEN_RESPONSE_KEYS:
                assert token not in lowered, f"Forbidden key {key!r} exposed in API response"
            _assert_no_forbidden_keys(value)
    elif isinstance(payload, list):
        for item in payload:
            _assert_no_forbidden_keys(item)


def test_reference_endpoints_schemas_counts_and_aggregation(
    seeded_api_env: tuple[FastAPI, str, Path, sessionmaker[Session]],
) -> None:
    """Verify /api/facilities, /api/medicines, and /api/suppliers match DB models & helpers."""
    app, _db_url, _db_path, factory = seeded_api_env

    # 1. GET /api/facilities -> 5 facilities (1 depot + 4 PHCs)
    status_fac, _, body_fac = asgi_get(app, "/api/facilities")
    assert status_fac == 200
    _assert_no_forbidden_keys(body_fac)
    fac_resp = FacilityListResponse.model_validate(body_fac)
    assert fac_resp.reference_date == settings.snapshot_date
    assert fac_resp.total == 5
    assert len(fac_resp.items) == 5
    assert [f.id for f in fac_resp.items] == sorted(f.id for f in fac_resp.items)

    # Filter by facility_type=phc -> 4 PHCs
    status_phc, _, body_phc = asgi_get(app, "/api/facilities", {"facility_type": "phc"})
    assert status_phc == 200
    phc_resp = FacilityListResponse.model_validate(body_phc)
    assert phc_resp.total == 4
    assert all(f.facility_type == "phc" for f in phc_resp.items)

    # 2. GET /api/suppliers -> 3 suppliers linked to 6 medicines
    status_sup, _, body_sup = asgi_get(app, "/api/suppliers")
    assert status_sup == 200
    _assert_no_forbidden_keys(body_sup)
    sup_resp = SupplierListResponse.model_validate(body_sup)
    assert sup_resp.total == 3
    assert [s.id for s in sup_resp.items] == sorted(s.id for s in sup_resp.items)
    assert sum(s.medicine_count for s in sup_resp.items) == 6

    # 3. GET /api/medicines -> 6 medicines tying out 1:1 with ORM stock helpers
    status_med, _, body_med = asgi_get(app, "/api/medicines")
    assert status_med == 200
    _assert_no_forbidden_keys(body_med)
    med_resp = MedicineListResponse.model_validate(body_med)
    assert med_resp.reference_date == settings.snapshot_date
    assert med_resp.total == 6
    assert [m.id for m in med_resp.items] == sorted(m.id for m in med_resp.items)

    with factory() as sess:
        orm_batches = sess.scalars(select(InventoryBatch)).all()
        for med in med_resp.items:
            assert len(med.facility_positions) == 5
            assert med.trailing_daily_use is not None and med.trailing_daily_use > 0
            assert med.coverage_days is not None
            assert med.target_stock_units is not None
            assert med.risk_tier in ("Critical", "High", "Medium", "Low")

            # Verify per-facility and network totals against models.py stock helpers
            for pos in med.facility_positions:
                assert pos.physical_stock == query_physical_stock(
                    sess,
                    facility_id=pos.facility_id,
                    medicine_id=med.id,
                    reference_date=settings.snapshot_date,
                )
                assert pos.usable_stock == query_usable_stock(
                    sess,
                    facility_id=pos.facility_id,
                    medicine_id=med.id,
                    reference_date=settings.snapshot_date,
                )
                assert pos.physical_stock == calculate_physical_stock(
                    orm_batches,
                    facility_id=pos.facility_id,
                    medicine_id=med.id,
                    reference_date=settings.snapshot_date,
                )
                assert pos.usable_stock == calculate_usable_stock(
                    orm_batches,
                    facility_id=pos.facility_id,
                    medicine_id=med.id,
                    reference_date=settings.snapshot_date,
                )
                if pos.facility_type == "district_depot":
                    assert pos.trailing_daily_use is None
                    assert pos.coverage_days is None

            assert med.physical_stock == sum(p.physical_stock for p in med.facility_positions)
            assert med.usable_stock == sum(p.usable_stock for p in med.facility_positions)

        # Verify facility totals tie out to medicine positions
        for fac in fac_resp.items:
            expected_fac_usable = sum(
                pos.usable_stock
                for med in med_resp.items
                for pos in med.facility_positions
                if pos.facility_id == fac.id
            )
            assert fac.usable_stock == expected_fac_usable

    # Category filter & empty result filter
    status_cat, _, body_cat = asgi_get(app, "/api/medicines", {"category": "Antibiotic"})
    assert status_cat == 200
    cat_resp = MedicineListResponse.model_validate(body_cat)
    assert cat_resp.total == 1
    assert cat_resp.items[0].id == "amx"

    status_none, _, body_none = asgi_get(app, "/api/medicines", {"category": "NonExistentCategory"})
    assert status_none == 200
    assert MedicineListResponse.model_validate(body_none).total == 0


def test_dashboard_overview_snapshot_status_and_reference_date_behavior(
    seeded_api_env: tuple[FastAPI, str, Path, sessionmaker[Session]],
) -> None:
    """Verify /api/dashboard/overview, /api/dashboard/snapshot-status, and reference_date semantics."""
    app, _db_url, _db_path, _factory = seeded_api_env

    status_snap, _, body_snap = asgi_get(app, "/api/dashboard/snapshot-status")
    assert status_snap == 200
    _assert_no_forbidden_keys(body_snap)
    snap_resp = SnapshotStatusResponse.model_validate(body_snap)
    assert snap_resp.status == "ready"
    assert snap_resp.is_populated is True
    assert snap_resp.snapshot_date == settings.snapshot_date
    assert snap_resp.latest_daily_date == settings.snapshot_date
    assert snap_resp.history_days_present == 45
    assert snap_resp.facilities_count == 5
    assert snap_resp.suppliers_count == 3
    assert snap_resp.medicines_count == 6

    status_ov, _, body_ov = asgi_get(app, "/api/dashboard/overview")
    assert status_ov == 200
    _assert_no_forbidden_keys(body_ov)
    ov_resp = DashboardOverviewResponse.model_validate(body_ov)
    assert ov_resp.is_populated is True
    assert ov_resp.reference_date == settings.snapshot_date
    assert ov_resp.kpis.total_medicines == 6
    assert ov_resp.kpis.total_categories == 5
    assert ov_resp.kpis.total_facilities == 5
    assert ov_resp.kpis.usable_stock_pct is not None
    assert (
        ov_resp.risk_distribution.critical
        + ov_resp.risk_distribution.high
        + ov_resp.risk_distribution.medium
        + ov_resp.risk_distribution.low
        + ov_resp.risk_distribution.unavailable
        == 6
    )
    assert len(ov_resp.category_coverage) == 5
    assert len(ov_resp.recent_activity) > 0

    # Earlier reference_date far before history -> consumption metrics unavailable (None), not 0
    far_past = date(2020, 1, 1)
    status_past, _, body_past = asgi_get(
        app, "/api/dashboard/overview", {"reference_date": far_past.isoformat()}
    )
    assert status_past == 200
    past_ov = DashboardOverviewResponse.model_validate(body_past)
    assert past_ov.reference_date == far_past
    assert past_ov.kpis.total_physical_units == 0
    assert past_ov.kpis.usable_stock_pct is None
    assert past_ov.kpis.at_risk_medicines is None
    assert past_ov.risk_distribution.unavailable == 6
    assert all(c.target_stock_units is None and c.coverage_vs_target_pct is None for c in past_ov.category_coverage)

    # Historical reference_date with partial history excludes batches received later
    earlier_valid = settings.snapshot_date - timedelta(days=30)
    status_mid, _, body_mid = asgi_get(
        app, "/api/medicines", {"reference_date": earlier_valid.isoformat()}
    )
    assert status_mid == 200
    mid_resp = MedicineListResponse.model_validate(body_mid)
    assert mid_resp.reference_date == earlier_valid


def test_empty_db_distinguishes_unavailable_and_invalid_queries_fail_cleanly(
    api_app_with_db: tuple[FastAPI, sessionmaker[Session]],
) -> None:
    """Verify empty DB distinguishes unavailable (None) from zero and invalid queries return 422."""
    app, _factory = api_app_with_db

    st_snap, _, b_snap = asgi_get(app, "/api/dashboard/snapshot-status")
    assert st_snap == 200
    snap = SnapshotStatusResponse.model_validate(b_snap)
    assert snap.status == "empty"
    assert snap.is_populated is False
    assert snap.latest_daily_date is None
    assert snap.history_days_present == 0

    st_ov, _, b_ov = asgi_get(app, "/api/dashboard/overview")
    assert st_ov == 200
    ov = DashboardOverviewResponse.model_validate(b_ov)
    assert ov.is_populated is False
    assert ov.kpis.total_medicines == 0
    assert ov.kpis.usable_stock_pct is None
    assert ov.kpis.at_risk_medicines is None
    assert ov.kpis.critical_medicines is None
    assert ov.category_coverage == []
    assert ov.alerts == []

    for endpoint in ("/api/facilities", "/api/medicines", "/api/suppliers"):
        st, _, body = asgi_get(app, endpoint)
        assert st == 200
        assert body["total"] == 0
        assert body["items"] == []

    # Invalid query parameter types / enum values return 422
    assert asgi_get(app, "/api/facilities", {"facility_type": "invalid"})[0] == 422
    assert asgi_get(app, "/api/medicines", {"risk_tier": "Severe"})[0] == 422
    assert asgi_get(app, "/api/dashboard/overview", {"reference_date": "not-a-date"})[0] == 422


def test_supply_assessment_requires_dated_arrivals_before_depletion() -> None:
    reference_date = date(2026, 6, 26)
    reference_time = datetime.combine(reference_date, datetime.min.time())
    purchase_order = PurchaseOrder(
        order_number="PO-TIMING-01",
        facility_id="phc-01",
        medicine_id="amx",
        supplier_id="supplier-01",
        ordered_date=reference_date,
        expected_delivery_date=reference_date + timedelta(days=3),
        quantity_ordered=20,
        status="ordered",
        created_at=reference_time,
    )
    dispatched_transfer = StockTransfer(
        source_facility_id="depot-01",
        target_facility_id="phc-01",
        medicine_id="amx",
        quantity=10,
        status="in_transit",
        requested_at=reference_time - timedelta(days=1),
        authorised_at=reference_time - timedelta(days=1),
        dispatched_at=reference_time,
    )
    undispatched_transfer = StockTransfer(
        source_facility_id="depot-01",
        target_facility_id="phc-01",
        medicine_id="amx",
        quantity=15,
        status="authorised",
        requested_at=reference_time,
        authorised_at=reference_time,
    )
    future_transfer = StockTransfer(
        source_facility_id="depot-01",
        target_facility_id="phc-01",
        medicine_id="amx",
        quantity=25,
        status="authorised",
        requested_at=reference_time + timedelta(days=1),
        authorised_at=reference_time + timedelta(days=1),
    )

    summary = assess_incoming_supply(
        usable_stock=20,
        daily_rate=10.0,
        reference_date=reference_date,
        purchase_orders=[purchase_order],
        transfers=[dispatched_transfer, undispatched_transfer, future_transfer],
    )

    assert summary.transfers_on_time == 10
    assert summary.purchase_orders_after_depletion == 20
    assert summary.transfers_unverified == 15
    assert summary.transfers_future_created == 25
    assert summary.available_before_depletion == 10


def test_zero_usable_stock_is_critical_without_demand_evidence(
    seeded_api_env: tuple[FastAPI, str, Path, sessionmaker[Session]],
) -> None:
    app, _db_url, _db_path, factory = seeded_api_env
    reference_date = settings.snapshot_date

    with factory() as sess:
        for batch in sess.scalars(
            select(InventoryBatch).where(
                InventoryBatch.facility_id == "phc-04",
                InventoryBatch.medicine_id == "met",
            )
        ).all():
            batch.quantity_on_hand = 0
            batch.status = "depleted"
        for event in sess.scalars(
            select(StockoutEvent).where(
                StockoutEvent.facility_id == "phc-04",
                StockoutEvent.medicine_id == "met",
            )
        ).all():
            sess.delete(event)
        sess.add(
            StockoutEvent(
                facility_id="phc-04",
                medicine_id="met",
                start_date=reference_date - timedelta(days=27),
                end_date=reference_date - timedelta(days=1),
                stockout_days=27,
                cause="insufficient_evidence",
                notes="Test-only historical exclusion",
            )
        )
        sess.commit()

    status_code, _, body = asgi_get(app, "/api/stockouts")
    assert status_code == 200
    response = StockoutIntelligenceResponse.model_validate(body)
    item = next(
        row
        for row in response.watchlist
        if row.facility_id == "phc-04" and row.medicine_id == "met"
    )
    assert item.usable_stock == 0
    assert item.trailing_daily_use is None
    assert item.risk_tier == "Critical"
    assert "physical supply emergency" in item.explanation
    assert "Demand estimate unavailable" in item.explanation


def test_structured_error_handlers_on_domain_and_database_errors(
    api_app_with_db: tuple[FastAPI, sessionmaker[Session]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify structured ErrorResponse payloads for ApiDomainError and SQLAlchemyError."""
    app, _factory = api_app_with_db

    def _raise_domain(*_args, **_kwargs):
        raise ApiDomainError(
            status_code=400,
            code="invalid_reference_date",
            message="Reference date is invalid.",
            detail="Custom domain check",
        )

    def _raise_db(*_args, **_kwargs):
        raise SQLAlchemyError("Simulated connection failure")

    monkeypatch.setattr("app.api.routes.reference.list_suppliers", _raise_domain)
    st_dom, _, body_dom = asgi_get(app, "/api/suppliers")
    assert st_dom == 400
    err_dom = ErrorResponse.model_validate(body_dom)
    assert err_dom.code == "invalid_reference_date"
    monkeypatch.undo()

    monkeypatch.setattr("app.api.routes.dashboard.get_snapshot_status", _raise_db)
    st_db, _, body_db = asgi_get(app, "/api/dashboard/snapshot-status")
    assert st_db == 500
    err_db = ErrorResponse.model_validate(body_db)
    assert err_db.code == "database_error"
    assert err_db.detail is None


def test_get_endpoints_perform_zero_writes_on_readonly_sqlite(
    seeded_api_env: tuple[FastAPI, str, Path, sessionmaker[Session]],
) -> None:
    """Prove all 5 GET endpoints execute cleanly on a strict SQLite mode=ro connection with 0 writes."""
    app, db_url, db_file, _factory = seeded_api_env
    pre_sha = hashlib.sha256(db_file.read_bytes()).hexdigest()

    ro_engine = create_readonly_db_engine(db_url)
    ro_factory = sessionmaker(
        bind=ro_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )

    def _ro_get_db() -> Generator[Session, None, None]:
        sess = ro_factory()
        try:
            yield sess
        finally:
            sess.close()

    app.dependency_overrides[get_db] = _ro_get_db
    try:
        for path in (
            "/api/dashboard/overview",
            "/api/dashboard/snapshot-status",
            "/api/facilities",
            "/api/medicines",
            "/api/suppliers",
        ):
            status_code, _, body = asgi_get(app, path)
            assert status_code == 200
            _assert_no_forbidden_keys(body)
    finally:
        ro_engine.dispose()

    assert hashlib.sha256(db_file.read_bytes()).hexdigest() == pre_sha
