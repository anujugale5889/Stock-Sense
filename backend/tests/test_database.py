"""Step 2A verification tests for schema, constraints, WAL, Alembic, and stock helpers."""

import sqlite3
from datetime import date
from pathlib import Path

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import BACKEND_DIR, _normalize_sqlite_url, settings
from app.db.base import Base
from app.db.models import (
    DailyConsumption,
    Facility,
    InventoryBatch,
    InventoryTransaction,
    Medicine,
    ProcurementDraftItem,
    StockoutEvent,
    StockTransfer,
    Supplier,
    calculate_physical_stock,
    calculate_usable_stock,
    query_physical_stock,
    query_usable_stock,
)
from app.db.session import create_db_engine
from tests.conftest import make_alembic_config

EXPECTED_TABLES = {
    "facilities",
    "suppliers",
    "medicines",
    "inventory_batches",
    "daily_consumption",
    "stockout_events",
    "purchase_orders",
    "stock_transfers",
    "procurement_draft_items",
    "activity_logs",
}


def _seed_minimal_reference_entities(db: Session) -> None:
    """Insert minimal supplier, facilities, and medicines for constraint tests."""
    sup = Supplier(
        id="sup-01",
        code="SUP-01",
        name="Regional Medical Supply",
        region="North",
        expected_lead_time_days=4,
        lead_time_std_days=1.0,
    )
    depot = Facility(
        id="depot-01",
        code="DEP-01",
        name="District Depot",
        facility_type="district_depot",
        region="North",
    )
    phc1 = Facility(
        id="phc-01",
        code="PHC-01",
        name="PHC Alpha",
        facility_type="phc",
        parent_facility_id="depot-01",
        region="North",
    )
    phc2 = Facility(
        id="phc-02",
        code="PHC-02",
        name="PHC Beta",
        facility_type="phc",
        parent_facility_id="depot-01",
        region="North",
    )
    med1 = Medicine(
        id="amx",
        name="Amoxicillin 500 mg",
        category="Antibiotic",
        unit="capsule",
        preferred_supplier_id="sup-01",
    )
    med2 = Medicine(
        id="met",
        name="Metformin 500 mg",
        category="Antidiabetic",
        unit="tablet",
        preferred_supplier_id="sup-01",
    )
    db.add_all([sup, depot, phc1, phc2, med1, med2])
    db.commit()


def test_windows_safe_sqlite_path_resolution() -> None:
    """Ensure SQLite paths resolve cleanly as absolute POSIX URLs on Windows."""
    expected_path = (BACKEND_DIR / "data" / "stock_sense.db").resolve().as_posix()
    assert settings.database_url == f"sqlite:///{expected_path}"
    assert settings.snapshot_date == date(2026, 6, 26)
    assert settings.history_days == 450
    assert isinstance(settings.simulation_seed, int)

    rel_normalized = _normalize_sqlite_url("sqlite:///data/custom.db")
    expected_custom = (BACKEND_DIR / "data" / "custom.db").resolve().as_posix()
    assert rel_normalized == f"sqlite:///{expected_custom}"
    assert _normalize_sqlite_url("sqlite:///:memory:") == "sqlite:///:memory:"


def test_sqlite_pragmas_wal_and_foreign_keys(migrated_engine) -> None:
    """Confirm SQLite enforces foreign_keys=ON and journal_mode=WAL on file DBs."""
    with migrated_engine.connect() as conn:
        fk_enabled = conn.execute(text("PRAGMA foreign_keys")).scalar_one()
        journal_mode = conn.execute(text("PRAGMA journal_mode")).scalar_one()
    assert fk_enabled == 1
    assert str(journal_mode).lower() == "wal"


def test_project_database_migrated_readonly() -> None:
    """Strict read-only URI check that the project DB has all 10 tables and a valid revision."""
    db_path = (BACKEND_DIR / "data" / "stock_sense.db").resolve()
    assert db_path.exists()
    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    try:
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        assert EXPECTED_TABLES.issubset(tables)
        assert "alembic_version" in tables

        current_rev = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        cfg = make_alembic_config(settings.database_url)
        script_dir = ScriptDirectory.from_config(cfg)
        assert script_dir.get_revision(current_rev) is not None
    finally:
        conn.close()


def test_alembic_upgrade_downgrade_upgrade_disposable(tmp_path: Path) -> None:
    """Verify reversible Alembic lifecycle on a disposable temporary database only."""
    disposable_url = f"sqlite:///{(tmp_path / 'disposable_alembic.db').resolve().as_posix()}"
    cfg = make_alembic_config(disposable_url)

    command.upgrade(cfg, "head")
    eng = create_db_engine(disposable_url)
    try:
        assert EXPECTED_TABLES.issubset(set(inspect(eng).get_table_names()))
        with eng.connect() as conn:
            mc = MigrationContext.configure(conn)
            diff = compare_metadata(mc, Base.metadata)
        assert diff == [], f"Schema drift detected between models and migration: {diff}"
    finally:
        eng.dispose()

    command.downgrade(cfg, "base")
    eng = create_db_engine(disposable_url)
    try:
        remaining = set(inspect(eng).get_table_names())
        assert EXPECTED_TABLES.isdisjoint(remaining)
    finally:
        eng.dispose()

    command.upgrade(cfg, "head")
    eng = create_db_engine(disposable_url)
    try:
        assert EXPECTED_TABLES.issubset(set(inspect(eng).get_table_names()))
    finally:
        eng.dispose()


def test_foreign_key_enforcement(db_session: Session) -> None:
    """Invalid foreign keys must raise IntegrityError."""
    bad_med = Medicine(
        id="bad",
        name="Unlinked Med",
        category="Test",
        unit="unit",
        preferred_supplier_id="missing-supplier",
    )
    db_session.add(bad_med)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_batch_check_constraints(db_session: Session) -> None:
    """Negative stock and reserved > on_hand must be rejected by CHECK constraints."""
    _seed_minimal_reference_entities(db_session)

    negative_stock = InventoryBatch(
        facility_id="phc-01",
        medicine_id="amx",
        batch_number="AMX-NEG",
        quantity_on_hand=-1,
        quantity_reserved=0,
        expiry_date=date(2026, 12, 1),
        received_date=date(2026, 6, 1),
        status="active",
    )
    db_session.add(negative_stock)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    over_reserved = InventoryBatch(
        facility_id="phc-01",
        medicine_id="amx",
        batch_number="AMX-RES",
        quantity_on_hand=50,
        quantity_reserved=51,
        expiry_date=date(2026, 12, 1),
        received_date=date(2026, 6, 1),
        status="active",
    )
    db_session.add(over_reserved)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    quarantined_without_date = InventoryBatch(
        facility_id="phc-01",
        medicine_id="amx",
        batch_number="AMX-Q-NODATE",
        quantity_on_hand=25,
        quantity_reserved=0,
        expiry_date=date(2026, 12, 1),
        received_date=date(2026, 6, 1),
        status="quarantined",
        quarantined_at=None,
    )
    db_session.add(quarantined_without_date)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_daily_reconciliation_check_constraint(db_session: Session) -> None:
    """Daily reconciliation CHECK must accept valid rows and reject mismatched totals."""
    _seed_minimal_reference_entities(db_session)

    # 100 + 50 + 20 + 5 - 30 - 10 - 3 = 132
    valid = DailyConsumption(
        facility_id="phc-01",
        medicine_id="amx",
        date=date(2026, 6, 26),
        opening_stock=100,
        receipts=50,
        transfers_in=20,
        adjustment_gains=5,
        units_dispensed=30,
        transfers_out=10,
        adjustment_losses=3,
        closing_stock=132,
        usable_closing_stock=100,
        is_synthetic=True,
    )
    db_session.add(valid)
    db_session.commit()

    invalid_usable = DailyConsumption(
        facility_id="phc-02",
        medicine_id="amx",
        date=date(2026, 6, 26),
        opening_stock=50,
        receipts=0,
        transfers_in=0,
        adjustment_gains=0,
        units_dispensed=10,
        transfers_out=0,
        adjustment_losses=0,
        closing_stock=40,
        usable_closing_stock=41,
        is_synthetic=True,
    )
    db_session.add(invalid_usable)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    invalid = DailyConsumption(
        facility_id="phc-01",
        medicine_id="met",
        date=date(2026, 6, 26),
        opening_stock=100,
        receipts=10,
        transfers_in=0,
        adjustment_gains=0,
        units_dispensed=20,
        transfers_out=0,
        adjustment_losses=0,
        closing_stock=999,
        is_synthetic=True,
    )
    db_session.add(invalid)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_transfer_and_draft_constraints(db_session: Session) -> None:
    """Check self-transfer and draft unit bounds constraints."""
    _seed_minimal_reference_entities(db_session)

    self_transfer = StockTransfer(
        source_facility_id="phc-01",
        target_facility_id="phc-01",
        medicine_id="amx",
        quantity=10,
        status="recommended",
    )
    db_session.add(self_transfer)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    out_of_range_draft = ProcurementDraftItem(
        facility_id="phc-01",
        medicine_id="amx",
        action_type="purchase",
        recommended_units=100,
        draft_units=1_000_000,
        status="draft",
    )
    db_session.add(out_of_range_draft)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_physical_and_usable_stock_scoped_calculations(db_session: Session) -> None:
    """Verify physical_stock and usable_stock are scoped by facility, medicine, and date."""
    _seed_minimal_reference_entities(db_session)
    ref_date = date(2026, 6, 26)

    batches = [
        # Eligible active batch at phc-01 for amx: 100 on hand, 25 reserved -> 75 usable
        InventoryBatch(
            facility_id="phc-01",
            medicine_id="amx",
            batch_number="AMX-A",
            quantity_on_hand=100,
            quantity_reserved=25,
            expiry_date=date(2026, 9, 1),
            received_date=date(2026, 6, 1),
            status="active",
        ),
        # Quarantined batch at phc-01 for amx: 40 physical, 0 usable
        InventoryBatch(
            facility_id="phc-01",
            medicine_id="amx",
            batch_number="AMX-Q",
            quantity_on_hand=40,
            quantity_reserved=0,
            expiry_date=date(2026, 9, 1),
            received_date=date(2026, 6, 1),
            status="quarantined",
            quarantined_at=date(2026, 6, 15),
        ),
        # Expired on ref_date (un-disposed): 15 physical, 0 usable
        InventoryBatch(
            facility_id="phc-01",
            medicine_id="amx",
            batch_number="AMX-EXP",
            quantity_on_hand=15,
            quantity_reserved=0,
            expiry_date=ref_date,
            received_date=date(2026, 1, 1),
            status="active",
        ),
        # Future batch received after ref_date: excluded from both on ref_date
        InventoryBatch(
            facility_id="phc-01",
            medicine_id="amx",
            batch_number="AMX-FUT",
            quantity_on_hand=80,
            quantity_reserved=0,
            expiry_date=date(2027, 1, 1),
            received_date=date(2026, 6, 27),
            status="active",
        ),
        # Different medicine at phc-01: must not leak into amx
        InventoryBatch(
            facility_id="phc-01",
            medicine_id="met",
            batch_number="MET-1",
            quantity_on_hand=300,
            quantity_reserved=10,
            expiry_date=date(2027, 1, 1),
            received_date=date(2026, 6, 1),
            status="active",
        ),
        # Different facility for amx: must not leak into phc-01
        InventoryBatch(
            facility_id="phc-02",
            medicine_id="amx",
            batch_number="AMX-PHC2",
            quantity_on_hand=500,
            quantity_reserved=0,
            expiry_date=date(2027, 1, 1),
            received_date=date(2026, 6, 1),
            status="active",
        ),
    ]
    db_session.add_all(batches)
    db_session.commit()

    # For (phc-01, amx, 2026-06-26): physical = 100 + 40 + 15 = 155; usable = 100 - 25 = 75
    assert (
        calculate_physical_stock(
            batches, facility_id="phc-01", medicine_id="amx", reference_date=ref_date
        )
        == 155
    )
    assert (
        calculate_usable_stock(
            batches, facility_id="phc-01", medicine_id="amx", reference_date=ref_date
        )
        == 75
    )
    assert (
        query_physical_stock(
            db_session, facility_id="phc-01", medicine_id="amx", reference_date=ref_date
        )
        == 155
    )
    assert (
        query_usable_stock(
            db_session, facility_id="phc-01", medicine_id="amx", reference_date=ref_date
        )
        == 75
    )

    # Confirm scoping to phc-02 and met works independently
    assert (
        query_usable_stock(
            db_session, facility_id="phc-02", medicine_id="amx", reference_date=ref_date
        )
        == 500
    )
    assert (
        query_usable_stock(
            db_session, facility_id="phc-01", medicine_id="met", reference_date=ref_date
        )
        == 290
    )


def test_stockout_insufficient_evidence_and_request_group_persistence(db_session: Session) -> None:
    """Verify insufficient_evidence cause constraint and request_group_id persistence."""
    _seed_minimal_reference_entities(db_session)

    valid_event = StockoutEvent(
        facility_id="phc-01",
        medicine_id="amx",
        start_date=date(2026, 6, 10),
        end_date=date(2026, 6, 11),
        stockout_days=2,
        estimated_unmet_units=None,
        cause="insufficient_evidence",
        notes="No observable operational evidence.",
    )
    db_session.add(valid_event)

    transfer = StockTransfer(
        source_facility_id="depot-01",
        target_facility_id="phc-01",
        medicine_id="amx",
        quantity=50,
        status="recommended",
        request_group_id="REQ-260610-0001",
    )
    db_session.add(transfer)
    db_session.commit()

    persisted_ev = db_session.query(StockoutEvent).filter_by(id=valid_event.id).one()
    assert persisted_ev.cause == "insufficient_evidence"
    persisted_tr = db_session.query(StockTransfer).filter_by(id=transfer.id).one()
    assert persisted_tr.request_group_id == "REQ-260610-0001"

    invalid_event = StockoutEvent(
        facility_id="phc-01",
        medicine_id="amx",
        start_date=date(2026, 6, 15),
        end_date=None,
        stockout_days=1,
        estimated_unmet_units=10,
        cause="unrecognized_cause",
    )
    db_session.add(invalid_event)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_migration_0002_upgrade_guards_populated_0001_tables(tmp_path: Path) -> None:
    """Verify 0002 refuses to guess defaults on populated 0001 daily_consumption or quarantined batches."""
    # Case 1: Populated daily_consumption at 0001
    db1_url = f"sqlite:///{(tmp_path / 'populated_daily_0001.db').resolve().as_posix()}"
    cfg1 = make_alembic_config(db1_url)
    command.upgrade(cfg1, "0001_initial_schema")

    eng1 = create_db_engine(db1_url)
    try:
        with eng1.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO suppliers (id, code, name, region, expected_lead_time_days, lead_time_std_days, is_active, created_at) "
                    "VALUES ('sup-01', 'SUP-01', 'Supplier', 'North', 3, 0.5, 1, '2026-01-01 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO facilities (id, code, name, facility_type, parent_facility_id, region, is_active, created_at) "
                    "VALUES ('phc-01', 'PHC-01', 'Clinic', 'phc', NULL, 'North', 1, '2026-01-01 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO medicines (id, name, category, unit, preferred_supplier_id, safety_buffer_days, target_coverage_days, expiry_alert_days, is_essential, created_at) "
                    "VALUES ('amx', 'Amoxicillin', 'Antibiotic', 'capsule', 'sup-01', 14, 28, 60, 1, '2026-01-01 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO daily_consumption (facility_id, medicine_id, date, opening_stock, receipts, transfers_in, adjustment_gains, units_dispensed, transfers_out, adjustment_losses, closing_stock, is_synthetic) "
                    "VALUES ('phc-01', 'amx', '2026-06-01', 100, 0, 0, 0, 10, 0, 0, 90, 1)"
                )
            )
    finally:
        eng1.dispose()

    with pytest.raises(RuntimeError, match="daily_consumption"):
        command.upgrade(cfg1, "head")

    eng1_check = create_db_engine(db1_url)
    try:
        with eng1_check.connect() as conn:
            assert (
                conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                == "0001_initial_schema"
            )
            assert conn.execute(text("SELECT COUNT(*) FROM daily_consumption")).scalar_one() == 1
    finally:
        eng1_check.dispose()

    # Case 2: Empty daily_consumption, but quarantined batch present at 0001 (no quarantined_at column yet)
    db2_url = f"sqlite:///{(tmp_path / 'populated_quar_0001.db').resolve().as_posix()}"
    cfg2 = make_alembic_config(db2_url)
    command.upgrade(cfg2, "0001_initial_schema")

    eng2 = create_db_engine(db2_url)
    try:
        with eng2.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO suppliers (id, code, name, region, expected_lead_time_days, lead_time_std_days, is_active, created_at) "
                    "VALUES ('sup-01', 'SUP-01', 'Supplier', 'North', 3, 0.5, 1, '2026-01-01 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO facilities (id, code, name, facility_type, parent_facility_id, region, is_active, created_at) "
                    "VALUES ('phc-01', 'PHC-01', 'Clinic', 'phc', NULL, 'North', 1, '2026-01-01 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO medicines (id, name, category, unit, preferred_supplier_id, safety_buffer_days, target_coverage_days, expiry_alert_days, is_essential, created_at) "
                    "VALUES ('amx', 'Amoxicillin', 'Antibiotic', 'capsule', 'sup-01', 14, 28, 60, 1, '2026-01-01 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO inventory_batches (facility_id, medicine_id, batch_number, quantity_on_hand, quantity_reserved, expiry_date, received_date, status, reviewed_at, created_at, updated_at) "
                    "VALUES ('phc-01', 'amx', 'AMX-Q1', 20, 0, '2026-12-01', '2026-05-01', 'quarantined', NULL, '2026-05-01 00:00:00', '2026-05-01 00:00:00')"
                )
            )
    finally:
        eng2.dispose()

    with pytest.raises(RuntimeError, match="quarantined"):
        command.upgrade(cfg2, "head")

    eng2_check = create_db_engine(db2_url)
    try:
        with eng2_check.connect() as conn:
            assert (
                conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                == "0001_initial_schema"
            )
            assert (
                conn.execute(text("SELECT COUNT(*) FROM inventory_batches")).scalar_one() == 1
            )
    finally:
        eng2_check.dispose()


def test_migration_0002_downgrade_safeguard_with_and_without_insufficient_evidence(
    tmp_path: Path,
) -> None:
    """Verify 0002 downgrade aborts safely on insufficient_evidence rows and succeeds otherwise."""
    # Case 1: Downgrade with insufficient_evidence row -> must abort and preserve 0002 schema & data
    db_abort_url = f"sqlite:///{(tmp_path / 'downgrade_abort.db').resolve().as_posix()}"
    cfg_abort = make_alembic_config(db_abort_url)
    command.upgrade(cfg_abort, "head")

    eng_abort = create_db_engine(db_abort_url)
    try:
        with Session(eng_abort) as sess:
            _seed_minimal_reference_entities(sess)
            sess.add(
                StockoutEvent(
                    facility_id="phc-01",
                    medicine_id="amx",
                    start_date=date(2026, 6, 10),
                    end_date=None,
                    stockout_days=1,
                    estimated_unmet_units=None,
                    cause="insufficient_evidence",
                    notes="Keep intact on aborted downgrade",
                )
            )
            sess.commit()
    finally:
        eng_abort.dispose()

    with pytest.raises(RuntimeError, match="insufficient_evidence"):
        command.downgrade(cfg_abort, "0001_initial_schema")

    eng_abort_verify = create_db_engine(db_abort_url)
    try:
        insp = inspect(eng_abort_verify)
        assert "usable_closing_stock" in {
            c["name"] for c in insp.get_columns("daily_consumption")
        }
        assert "quarantined_at" in {c["name"] for c in insp.get_columns("inventory_batches")}
        assert "request_group_id" in {c["name"] for c in insp.get_columns("stock_transfers")}
        with eng_abort_verify.connect() as conn:
            assert (
                conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                == "0002_step2b_observability_refinements"
            )
            assert (
                conn.execute(
                    text("SELECT COUNT(*) FROM stockout_events WHERE cause = 'insufficient_evidence'")
                ).scalar_one()
                == 1
            )
    finally:
        eng_abort_verify.dispose()

    # Case 2: Downgrade without insufficient_evidence rows -> cleanly returns to 0001
    db_ok_url = f"sqlite:///{(tmp_path / 'downgrade_ok.db').resolve().as_posix()}"
    cfg_ok = make_alembic_config(db_ok_url)
    command.upgrade(cfg_ok, "head")

    eng_ok = create_db_engine(db_ok_url)
    try:
        with Session(eng_ok) as sess:
            _seed_minimal_reference_entities(sess)
            sess.add(
                StockoutEvent(
                    facility_id="phc-01",
                    medicine_id="amx",
                    start_date=date(2026, 6, 10),
                    end_date=date(2026, 6, 12),
                    stockout_days=3,
                    estimated_unmet_units=45,
                    cause="supplier_delay",
                    notes="Allowed in 0001",
                )
            )
            sess.commit()
    finally:
        eng_ok.dispose()

    command.downgrade(cfg_ok, "0001_initial_schema")

    eng_ok_verify = create_db_engine(db_ok_url)
    try:
        insp_ok = inspect(eng_ok_verify)
        assert "usable_closing_stock" not in {
            c["name"] for c in insp_ok.get_columns("daily_consumption")
        }
        assert "quarantined_at" not in {
            c["name"] for c in insp_ok.get_columns("inventory_batches")
        }
        assert "request_group_id" not in {
            c["name"] for c in insp_ok.get_columns("stock_transfers")
        }
        with eng_ok_verify.connect() as conn:
            assert (
                conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                == "0001_initial_schema"
            )
            assert (
                conn.execute(
                    text("SELECT COUNT(*) FROM stockout_events WHERE cause = 'supplier_delay'")
                ).scalar_one()
                == 1
            )
    finally:
        eng_ok_verify.dispose()


def test_migration_0003_ledger_safeguard_and_readonly_engine(tmp_path: Path) -> None:
    """Verify 0003 upgrade/downgrade guard on inventory_transactions and read_only=True enforcement."""
    from sqlalchemy.exc import OperationalError

    db_url = f"sqlite:///{(tmp_path / 'mig0003.db').resolve().as_posix()}"
    cfg = make_alembic_config(db_url)
    command.upgrade(cfg, "0002_step2b_observability_refinements")

    eng2 = create_db_engine(db_url)
    try:
        with Session(eng2) as sess:
            _seed_minimal_reference_entities(sess)
            sess.add(
                InventoryBatch(
                    facility_id="phc-01",
                    medicine_id="amx",
                    batch_number="AMX-0003",
                    quantity_on_hand=100,
                    quantity_reserved=0,
                    expiry_date=date(2026, 12, 1),
                    received_date=date(2026, 6, 1),
                    status="active",
                )
            )
            sess.commit()
    finally:
        eng2.dispose()

    # Additive upgrade 0002 -> 0003 preserves existing seeded rows
    command.upgrade(cfg, "head")
    ro_eng = create_db_engine(db_url, read_only=True)
    try:
        with ro_eng.connect() as conn:
            assert (
                conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                == "0003_operational_inventory_ledger"
            )
            assert (
                conn.execute(text("SELECT quantity_on_hand FROM inventory_batches")).scalar_one()
                == 100
            )
            with pytest.raises(OperationalError):
                conn.execute(text("DELETE FROM facilities"))
    finally:
        ro_eng.dispose()

    # Empty inventory_transactions -> downgrade to 0002 succeeds
    command.downgrade(cfg, "0002_step2b_observability_refinements")
    command.upgrade(cfg, "head")

    # Populated inventory_transactions -> downgrade aborts safely
    eng3 = create_db_engine(db_url)
    try:
        with Session(eng3) as sess:
            batch_id = sess.query(InventoryBatch.id).scalar()
            sess.add(
                InventoryTransaction(
                    facility_id="phc-01",
                    medicine_id="amx",
                    batch_id=int(batch_id),
                    transaction_type="receipt",
                    quantity=20,
                    batch_quantity_before=100,
                    batch_quantity_after=120,
                    transaction_date=date(2026, 12, 9),
                    reference_code="REC-TEST-1",
                    notes="Unit test ledger entry",
                    recorded_by="Test Operator",
                )
            )
            sess.commit()
    finally:
        eng3.dispose()

    with pytest.raises(RuntimeError, match="inventory_transactions"):
        command.downgrade(cfg, "0002_step2b_observability_refinements")
