"""Phase 2A disposable-DB integration tests for the synthetic data pipeline."""

import hashlib
import json
from pathlib import Path
import sqlite3

from alembic import command
import pandas as pd
import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from app.core.config import BACKEND_DIR, _normalize_data_path, settings
from app.data_gen import pipeline as pipeline_mod
from app.data_gen.fingerprint import OPERATIONAL_TABLE_MODELS, compute_operational_db_fingerprint
from app.data_gen.pipeline import (
    GROUND_TRUTH_COLUMNS,
    backup_sqlite_database,
    build_alembic_config,
    create_readonly_db_engine,
    default_ground_truth_path,
    default_manifest_path,
    inspect_database_state,
    main as pipeline_main,
    run_initialization_pipeline,
    seed_operational_database,
    verify_initialized_environment,
)
from app.data_gen.simulator import run_simulation
from app.db.session import create_db_engine


def _disposable_urls(tmp_path: Path, name: str = "disp.db") -> tuple[Path, str]:
    db_path = (tmp_path / name).resolve()
    return db_path, f"sqlite:///{db_path.as_posix()}"


def test_full_pipeline_from_0001_backup_upgrade_seed_and_idempotency(tmp_path: Path) -> None:
    """Verify full 450-day 0001->0002 backup, upgrade, seeding, CSV/manifest, and no-op rerun."""
    db_path, db_url = _disposable_urls(tmp_path, "full_0001.db")
    command.upgrade(build_alembic_config(db_url), "0001_initial_schema")

    gt_path = tmp_path / "ground_truth" / "synthetic_ground_truth.csv"
    mf_path = tmp_path / "dataset_manifest.json"
    bkp_dir = tmp_path / "backups"

    report = run_initialization_pipeline(
        database_url=db_url,
        ground_truth_path=gt_path,
        manifest_path=mf_path,
        backup_dir=bkp_dir,
    )

    assert report.status == "initialized"
    assert report.verification_status == "complete"
    assert report.migration.action == "upgraded"
    assert report.migration.previous_revision == "0001_initial_schema"
    assert report.migration.current_revision == "0003_operational_inventory_ledger"
    assert report.migration.backup_path is not None
    assert report.migration.backup_path.exists()
    assert report.seeding.action == "seeded"
    assert report.verification.verified is True
    assert report.verification.row_counts["daily_consumption"] == 13_500
    assert report.verification.ground_truth_rows == 10_800

    # Preserved pre-migration backup passes integrity check and stays on disk
    bkp_conn = sqlite3.connect(
        f"file:{report.migration.backup_path.as_posix()}?mode=ro",
        uri=True,
    )
    try:
        assert bkp_conn.execute("PRAGMA integrity_check").fetchone()[0].lower() == "ok"
        assert (
            bkp_conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
            == "0001_initial_schema"
        )
    finally:
        bkp_conn.close()

    # Ground-truth CSV uses strict LF endings and matches manifest hash
    raw_gt = gt_path.read_bytes()
    assert b"\r\n" not in raw_gt
    manifest = json.loads(mf_path.read_text(encoding="utf-8"))
    assert manifest["dataset"]["schema_revision"] == "0003_operational_inventory_ledger"
    assert manifest["dataset"]["seed"] == 42
    assert manifest["dataset"]["history_window"] == {
        "start_date": "2025-04-03",
        "end_date": "2026-06-26",
        "days": 450,
    }
    assert manifest["dataset"]["row_counts"]["daily_consumption"] == 13_500
    assert manifest["dataset"]["row_counts"]["ground_truth_rows"] == 10_800
    assert (
        manifest["dataset"]["fingerprints"]["ground_truth_fingerprint"]
        == report.verification.ground_truth_sha256
    )
    assert manifest["generation_metadata"]["verification_status"] == "complete"
    first_timestamp = manifest["generation_metadata"]["generated_at_utc"]

    # Second run must be a strict idempotent NO-OP without regenerating valid artifacts
    report_second = run_initialization_pipeline(
        database_url=db_url,
        ground_truth_path=gt_path,
        manifest_path=mf_path,
        backup_dir=bkp_dir,
    )
    assert report_second.status == "already_initialized"
    assert report_second.migration.action == "already_at_head"
    assert report_second.migration.backup_path is None
    assert report_second.seeding.action == "already_seeded"
    assert report_second.recovered_ground_truth is False
    assert report_second.recovered_manifest is False
    assert (
        report_second.verification.operational_tables_fingerprint
        == report.verification.operational_tables_fingerprint
    )
    manifest_second = json.loads(mf_path.read_text(encoding="utf-8"))
    assert manifest_second["generation_metadata"]["generated_at_utc"] == first_timestamp
    assert manifest_second["dataset"] == manifest["dataset"]
    assert db_path.exists()


def test_cross_resource_failure_recovery_and_stronger_idempotency(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify DB preservation when artifacts fail, and artifact recovery on corrupt/missing files."""
    _, db_url = _disposable_urls(tmp_path, "recovery.db")
    command.upgrade(build_alembic_config(db_url), "head")

    gt_path = tmp_path / "ground_truth" / "synthetic_ground_truth.csv"
    mf_path = tmp_path / "dataset_manifest.json"
    bkp_dir = tmp_path / "backups"

    # Case 1: Seeding succeeds & commits, but writing ground-truth CSV fails
    def _fail_gt_write(*_args, **_kwargs):
        raise OSError("Simulated disk error writing ground truth CSV")

    monkeypatch.setattr(pipeline_mod, "write_ground_truth_artifact", _fail_gt_write)
    with pytest.raises(RuntimeError, match="incomplete"):
        run_initialization_pipeline(
            database_url=db_url,
            ground_truth_path=gt_path,
            manifest_path=mf_path,
            backup_dir=bkp_dir,
            history_days=45,
        )
    monkeypatch.undo()

    # Committed DB must remain intact (never deleted or rolled back post-commit) and manifest marked incomplete
    assert not gt_path.exists()
    incomplete_manifest = json.loads(mf_path.read_text(encoding="utf-8"))
    assert incomplete_manifest["generation_metadata"]["verification_status"] == "incomplete"
    info_after_fail = inspect_database_state(db_url)
    assert info_after_fail.table_counts["daily_consumption"] == 30 * 45

    # Verify must fail while ground truth is missing / manifest is incomplete
    with pytest.raises((FileNotFoundError, RuntimeError)):
        verify_initialized_environment(
            database_url=db_url,
            manifest_path=mf_path,
            ground_truth_path=gt_path,
            sim=run_simulation(history_days=45),
        )

    # Retry recognizes matching DB fingerprint and safely recovers CSV + manifest without reseeding
    recovered = run_initialization_pipeline(
        database_url=db_url,
        ground_truth_path=gt_path,
        manifest_path=mf_path,
        backup_dir=bkp_dir,
        history_days=45,
    )
    assert recovered.status == "recovered_artifacts"
    assert recovered.seeding.action == "already_seeded"
    assert recovered.recovered_ground_truth is True
    assert recovered.recovered_manifest is True
    assert recovered.verification_status == "complete"
    assert gt_path.exists()

    # Case 2: Corrupt ground-truth CSV (hash & row-count mismatch) triggers safe CSV + manifest recovery
    lines = gt_path.read_text(encoding="utf-8").splitlines(keepends=True)
    gt_path.write_text("".join(lines[:-1]), encoding="utf-8", newline="\n")
    with pytest.raises(RuntimeError, match="SHA-256 mismatch"):
        verify_initialized_environment(
            database_url=db_url,
            manifest_path=mf_path,
            ground_truth_path=gt_path,
            sim=run_simulation(history_days=45),
        )

    repaired_gt = run_initialization_pipeline(
        database_url=db_url,
        ground_truth_path=gt_path,
        manifest_path=mf_path,
        backup_dir=bkp_dir,
        history_days=45,
    )
    assert repaired_gt.status == "recovered_artifacts"
    assert repaired_gt.seeding.action == "already_seeded"
    assert repaired_gt.recovered_ground_truth is True
    assert repaired_gt.recovered_manifest is False

    # Case 3: Corrupt/missing manifest alone recovers ONLY manifest without rewriting CSV
    mf_path.write_text("{corrupt json", encoding="utf-8")
    with pytest.raises(RuntimeError, match="Manifest verification failed"):
        verify_initialized_environment(
            database_url=db_url,
            manifest_path=mf_path,
            ground_truth_path=gt_path,
            sim=run_simulation(history_days=45),
        )

    repaired_mf = run_initialization_pipeline(
        database_url=db_url,
        ground_truth_path=gt_path,
        manifest_path=mf_path,
        backup_dir=bkp_dir,
        history_days=45,
    )
    assert repaired_mf.status == "recovered_artifacts"
    assert repaired_mf.seeding.action == "already_seeded"
    assert repaired_mf.recovered_ground_truth is False
    assert repaired_mf.recovered_manifest is True


def test_non_destructive_rejection_of_non_empty_and_unexpected_revision_dbs(tmp_path: Path) -> None:
    """Verify pipeline refuses populated 0001 DBs, mismatching 0002 DBs, and unknown revisions."""
    # Case 1: Populated 0001 DB -> pre-migration backup created, 0002 guard aborts, data preserved
    db1_path, db1_url = _disposable_urls(tmp_path, "populated_0001.db")
    command.upgrade(build_alembic_config(db1_url), "0001_initial_schema")
    eng1 = create_db_engine(db1_url)
    try:
        with eng1.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO suppliers (id, code, name, region, expected_lead_time_days, lead_time_std_days, is_active, created_at) "
                    "VALUES ('sup-01', 'SUP-01', 'Sup', 'North', 3, 0.5, 1, '2026-01-01 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO facilities (id, code, name, facility_type, parent_facility_id, region, is_active, created_at) "
                    "VALUES ('phc-01', 'PHC-01', 'PHC', 'phc', NULL, 'North', 1, '2026-01-01 00:00:00')"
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
                    "VALUES ('phc-01', 'amx', '2026-06-01', 50, 0, 0, 0, 5, 0, 0, 45, 1)"
                )
            )
    finally:
        eng1.dispose()

    bkp_dir1 = tmp_path / "backups1"
    with pytest.raises(RuntimeError, match="Alembic upgrade"):
        run_initialization_pipeline(
            database_url=db1_url,
            ground_truth_path=tmp_path / "gt1.csv",
            manifest_path=tmp_path / "mf1.json",
            backup_dir=bkp_dir1,
            history_days=30,
        )
    info1 = inspect_database_state(db1_url)
    assert info1.current_revision == "0001_initial_schema"
    assert info1.table_counts["daily_consumption"] == 1
    assert len(list(bkp_dir1.glob("*.db"))) == 1
    assert db1_path.exists()

    # Case 2: Non-empty 0002 DB with mismatching partial rows -> refuses destructive reset
    _, db2_url = _disposable_urls(tmp_path, "partial_0002.db")
    command.upgrade(build_alembic_config(db2_url), "head")
    eng2 = create_db_engine(db2_url)
    try:
        with eng2.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO suppliers (id, code, name, region, expected_lead_time_days, lead_time_std_days, is_active, created_at) "
                    "VALUES ('custom-sup', 'CUST', 'Existing Custom Supplier', 'West', 5, 1.0, 1, '2026-01-01 00:00:00')"
                )
            )
    finally:
        eng2.dispose()

    with pytest.raises(RuntimeError, match="refusing destructive reset"):
        run_initialization_pipeline(
            database_url=db2_url,
            ground_truth_path=tmp_path / "gt2.csv",
            manifest_path=tmp_path / "mf2.json",
            backup_dir=tmp_path / "backups2",
            history_days=30,
        )
    info2 = inspect_database_state(db2_url)
    assert info2.table_counts["suppliers"] == 1

    # Case 3: Unexpected Alembic revision -> aborts cleanly
    _, db3_url = _disposable_urls(tmp_path, "unknown_rev.db")
    command.upgrade(build_alembic_config(db3_url), "head")
    eng3 = create_db_engine(db3_url)
    try:
        with eng3.begin() as conn:
            conn.execute(text("UPDATE alembic_version SET version_num = '9999_unknown_rev'"))
    finally:
        eng3.dispose()

    with pytest.raises(RuntimeError, match="Unexpected Alembic revision"):
        run_initialization_pipeline(
            database_url=db3_url,
            ground_truth_path=tmp_path / "gt3.csv",
            manifest_path=tmp_path / "mf3.json",
            backup_dir=tmp_path / "backups3",
            history_days=30,
        )


def test_atomic_seeding_rollback_on_late_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify late seeding failure rolls back the entire transaction leaving 0 partial rows."""
    _, db_url = _disposable_urls(tmp_path, "rollback.db")
    command.upgrade(build_alembic_config(db_url), "head")
    sim = run_simulation(history_days=30)

    def _boom(*_args, **_kwargs):
        raise RuntimeError("Simulated pre-commit verification failure")

    monkeypatch.setattr(pipeline_mod, "_verify_snapshot_stock_parity", _boom)

    eng = create_db_engine(db_url)
    try:
        SessionFactory = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
        with SessionFactory() as session:
            with pytest.raises(RuntimeError, match="Simulated pre-commit verification failure"):
                seed_operational_database(session, sim)
    finally:
        eng.dispose()

    post_info = inspect_database_state(db_url)
    assert all(count == 0 for count in post_info.table_counts.values())
    assert set(post_info.table_counts.keys()) == {m.__tablename__ for m in OPERATIONAL_TABLE_MODELS}


def test_migration_failure_preserves_backup_and_never_overwrites_db(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify failed Alembic upgrade stops cleanly, preserves online backup, and never touches DB."""
    db_path, db_url = _disposable_urls(tmp_path, "mig_fail.db")
    command.upgrade(build_alembic_config(db_url), "0001_initial_schema")
    bkp_dir = tmp_path / "backups_fail"

    def _fail_upgrade(*_args, **_kwargs):
        raise RuntimeError("Simulated Alembic DDL error")

    monkeypatch.setattr(command, "upgrade", _fail_upgrade)
    with pytest.raises(RuntimeError, match="backup preserved at"):
        pipeline_mod.ensure_database_at_head(db_url, bkp_dir)
    monkeypatch.undo()

    backups = list(bkp_dir.glob("*.db"))
    assert len(backups) == 1
    bkp_conn = sqlite3.connect(f"file:{backups[0].as_posix()}?mode=ro", uri=True)
    try:
        assert bkp_conn.execute("PRAGMA integrity_check").fetchone()[0].lower() == "ok"
    finally:
        bkp_conn.close()

    info = inspect_database_state(db_url)
    assert info.current_revision == "0001_initial_schema"
    assert db_path.exists()

    # Also test explicit backup helper directly on disposable file
    extra_bkp = backup_sqlite_database(db_path, bkp_dir, label="manual_check")
    assert extra_bkp.exists()


def test_config_artifact_paths_and_project_isolation(tmp_path: Path) -> None:
    """Verify Windows-safe artifact path resolution and operational ground-truth boundary."""
    assert default_ground_truth_path() == (
        BACKEND_DIR / "data" / "ground_truth" / "synthetic_ground_truth.csv"
    ).resolve()
    assert default_manifest_path() == (BACKEND_DIR / "data" / "dataset_manifest.json").resolve()
    assert settings.data_dir == (BACKEND_DIR / "data").resolve()
    assert settings.backup_dir == (BACKEND_DIR / "data" / "backups").resolve()
    assert _normalize_data_path("data/custom_manifest.json") == (
        BACKEND_DIR / "data" / "custom_manifest.json"
    ).resolve()

    # Operational DB parity helper works cleanly alongside pipeline on disposable DB
    _, db_url = _disposable_urls(tmp_path, "parity.db")
    command.upgrade(build_alembic_config(db_url), "head")
    eng = create_db_engine(db_url)
    try:
        SessionFactory = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
        with SessionFactory() as session:
            empty_fp = compute_operational_db_fingerprint(session)
            assert isinstance(empty_fp, str) and len(empty_fp) == 64
    finally:
        eng.dispose()


def test_readonly_inspect_and_verify_use_mode_ro_without_create_db_engine(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify inspect and verify use SQLite mode=ro only and never invoke create_db_engine."""
    db_path, db_url = _disposable_urls(tmp_path, "ro_check.db")
    command.upgrade(build_alembic_config(db_url), "head")
    gt_path = tmp_path / "gt" / "synthetic_ground_truth.csv"
    mf_path = tmp_path / "dataset_manifest.json"
    bkp_dir = tmp_path / "backups"

    run_initialization_pipeline(
        database_url=db_url,
        ground_truth_path=gt_path,
        manifest_path=mf_path,
        backup_dir=bkp_dir,
        history_days=30,
    )

    # Switch disposable DB to DELETE journal mode so any accidental WAL write is detectable
    raw_conn = sqlite3.connect(str(db_path))
    try:
        raw_conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        mode_after = raw_conn.execute("PRAGMA journal_mode=DELETE").fetchone()[0]
        assert str(mode_after).lower() == "delete"
    finally:
        raw_conn.close()

    pre_sha = hashlib.sha256(db_path.read_bytes()).hexdigest()

    # Forbid writable create_db_engine and record every sqlite3.connect call
    def _forbid_rw_engine(*_args, **_kwargs):
        raise AssertionError("create_db_engine must not be called during read-only inspect/verify")

    recorded_connects: list[tuple[tuple, dict]] = []
    real_connect = sqlite3.connect

    def _spy_connect(*args, **kwargs):
        recorded_connects.append((args, kwargs))
        return real_connect(*args, **kwargs)

    monkeypatch.setattr(pipeline_mod, "create_db_engine", _forbid_rw_engine)
    monkeypatch.setattr(pipeline_mod.sqlite3, "connect", _spy_connect)

    sim_30 = run_simulation(history_days=30)
    insp = inspect_database_state(db_url)
    assert insp.current_revision == "0003_operational_inventory_ledger"
    assert insp.metadata_diff_count == 0

    ver = verify_initialized_environment(
        database_url=db_url,
        manifest_path=mf_path,
        ground_truth_path=gt_path,
        sim=sim_30,
    )
    assert ver.verified is True
    monkeypatch.undo()

    # Every sqlite3 connection used by inspect & verify must open with URI mode=ro
    assert len(recorded_connects) >= 3
    for args, kwargs in recorded_connects:
        assert kwargs.get("uri") is True
        assert str(args[0]).endswith("?mode=ro")

    # Confirm DB bytes and DELETE journal mode did not change
    assert hashlib.sha256(db_path.read_bytes()).hexdigest() == pre_sha
    chk_conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    try:
        assert str(chk_conn.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "delete"
    finally:
        chk_conn.close()

    # Direct write attempt on create_readonly_db_engine must fail
    ro_eng = create_readonly_db_engine(db_url)
    try:
        with ro_eng.connect() as conn:
            with pytest.raises(OperationalError):
                conn.execute(text("DELETE FROM suppliers"))
    finally:
        ro_eng.dispose()


def test_cli_initialize_requires_confirm_and_cli_inspect_verify_work(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify CLI initialize refuses without --confirm, and inspect/initialize --confirm/verify work on disposable DB."""
    db_path, db_url = _disposable_urls(tmp_path, "cli_disp.db")
    command.upgrade(build_alembic_config(db_url), "0001_initial_schema")
    pre_sha = hashlib.sha256(db_path.read_bytes()).hexdigest()

    monkeypatch.setattr(settings, "database_url", db_url)
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "backup_dir", tmp_path / "backups")

    # Without --confirm, initialize must refuse before calling run_initialization_pipeline or create_db_engine
    called = False

    def _forbid_run(*_args, **_kwargs):
        nonlocal called
        called = True
        raise AssertionError("run_initialization_pipeline must not execute without --confirm")

    monkeypatch.setattr(pipeline_mod, "run_initialization_pipeline", _forbid_run)
    rc_refused = pipeline_main(["initialize"])
    captured = capsys.readouterr()
    assert rc_refused == 2
    assert "--confirm" in captured.err
    assert called is False
    assert hashlib.sha256(db_path.read_bytes()).hexdigest() == pre_sha
    monkeypatch.undo()

    monkeypatch.setattr(settings, "database_url", db_url)
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "backup_dir", tmp_path / "backups")

    assert pipeline_main(["inspect"]) == 0
    inspect_out = json.loads(capsys.readouterr().out)
    assert inspect_out["current_revision"] == "0001_initial_schema"

    assert pipeline_main(["initialize", "--confirm"]) == 0
    init_out = json.loads(capsys.readouterr().out)
    assert init_out["status"] == "initialized"
    assert init_out["verification_status"] == "complete"

    assert pipeline_main(["verify"]) == 0
    verify_out = json.loads(capsys.readouterr().out)
    assert verify_out["verified"] is True
    assert verify_out["ground_truth_rows"] == 10_800


def test_rejection_equal_row_count_mismatch_unversioned_and_metadata_drift(tmp_path: Path) -> None:
    """Verify equal-row-count fingerprint mismatch, unversioned populated DB, and ORM drift abort safely."""
    # Case 1: Equal row count across all 10 tables, but tampered column value -> fingerprint mismatch rejects
    _, db_eq_url = _disposable_urls(tmp_path, "equal_count_mismatch.db")
    command.upgrade(build_alembic_config(db_eq_url), "head")
    run_initialization_pipeline(
        database_url=db_eq_url,
        ground_truth_path=tmp_path / "gt_eq.csv",
        manifest_path=tmp_path / "mf_eq.json",
        backup_dir=tmp_path / "bkp_eq",
        history_days=30,
    )
    eng_eq = create_db_engine(db_eq_url)
    try:
        with eng_eq.begin() as conn:
            conn.execute(text("UPDATE activity_logs SET title = 'tampered-title' WHERE id = 1"))
    finally:
        eng_eq.dispose()

    with pytest.raises(RuntimeError, match="refusing destructive reset"):
        run_initialization_pipeline(
            database_url=db_eq_url,
            ground_truth_path=tmp_path / "gt_eq.csv",
            manifest_path=tmp_path / "mf_eq.json",
            backup_dir=tmp_path / "bkp_eq",
            history_days=30,
        )
    ro_eq = create_readonly_db_engine(db_eq_url)
    try:
        with ro_eq.connect() as conn:
            assert (
                conn.execute(text("SELECT title FROM activity_logs WHERE id = 1")).scalar_one()
                == "tampered-title"
            )
    finally:
        ro_eq.dispose()

    # Case 2: Unversioned populated SQLite DB (no alembic_version) -> aborts cleanly
    unver_path, unver_url = _disposable_urls(tmp_path, "unversioned.db")
    u_conn = sqlite3.connect(str(unver_path))
    try:
        u_conn.execute("CREATE TABLE facilities (id TEXT PRIMARY KEY, name TEXT)")
        u_conn.execute("INSERT INTO facilities (id, name) VALUES ('dep-1', 'Custom')")
        u_conn.commit()
    finally:
        u_conn.close()

    with pytest.raises(RuntimeError, match="unversioned tables"):
        run_initialization_pipeline(
            database_url=unver_url,
            ground_truth_path=tmp_path / "gt_unv.csv",
            manifest_path=tmp_path / "mf_unv.json",
            backup_dir=tmp_path / "bkp_unv",
            history_days=30,
        )

    # Case 3: ORM metadata drift at head -> inspection flags drift and pipeline/verify abort
    _, drift_url = _disposable_urls(tmp_path, "drift.db")
    command.upgrade(build_alembic_config(drift_url), "head")
    eng_d = create_db_engine(drift_url)
    try:
        with eng_d.begin() as conn:
            conn.execute(text("ALTER TABLE facilities ADD COLUMN stray_col TEXT"))
    finally:
        eng_d.dispose()

    drift_info = inspect_database_state(drift_url)
    assert drift_info.metadata_diff_count is not None and drift_info.metadata_diff_count > 0
    with pytest.raises(RuntimeError, match="Schema drift detected"):
        run_initialization_pipeline(
            database_url=drift_url,
            ground_truth_path=tmp_path / "gt_d.csv",
            manifest_path=tmp_path / "mf_d.json",
            backup_dir=tmp_path / "bkp_d",
            history_days=30,
        )


def test_manifest_write_failure_recovery_csv_order_and_independent_manifest_parity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify manifest write failure recovery, CSV deterministic order, and two-pipeline dataset parity."""
    _, db_a_url = _disposable_urls(tmp_path / "run_a", "a.db")
    command.upgrade(build_alembic_config(db_a_url), "head")
    gt_a = tmp_path / "run_a" / "gt.csv"
    mf_a = tmp_path / "run_a" / "manifest.json"
    bkp_a = tmp_path / "run_a" / "backups"

    # Case 1: Fail specifically while writing manifest after DB seeding & GT CSV succeeded
    def _fail_manifest(*_args, **_kwargs):
        raise OSError("Simulated manifest permission failure")

    monkeypatch.setattr(pipeline_mod, "write_dataset_manifest", _fail_manifest)
    with pytest.raises(RuntimeError, match="Dataset manifest write failed"):
        run_initialization_pipeline(
            database_url=db_a_url,
            ground_truth_path=gt_a,
            manifest_path=mf_a,
            backup_dir=bkp_a,
            history_days=30,
        )
    monkeypatch.undo()

    # DB and GT CSV preserved; manifest missing; retry recovers manifest ONLY
    assert gt_a.exists()
    assert not mf_a.exists()
    recovered_a = run_initialization_pipeline(
        database_url=db_a_url,
        ground_truth_path=gt_a,
        manifest_path=mf_a,
        backup_dir=bkp_a,
        history_days=30,
    )
    assert recovered_a.status == "recovered_artifacts"
    assert recovered_a.seeding.action == "already_seeded"
    assert recovered_a.recovered_ground_truth is False
    assert recovered_a.recovered_manifest is True
    assert recovered_a.verification_status == "complete"

    # Case 2: Verify strict CSV deterministic sort order (facility_id, medicine_id, date) & LF endings
    raw_a = gt_a.read_bytes()
    assert b"\r\n" not in raw_a
    df_a = pd.read_csv(gt_a)
    assert list(df_a.columns) == GROUND_TRUTH_COLUMNS
    sort_keys = list(zip(df_a["facility_id"], df_a["medicine_id"], df_a["date"]))
    assert sort_keys == sorted(sort_keys)

    # Case 3: Second independent disposable pipeline produces identical manifest["dataset"] & CSV bytes
    _, db_b_url = _disposable_urls(tmp_path / "run_b", "b.db")
    command.upgrade(build_alembic_config(db_b_url), "0001_initial_schema")
    gt_b = tmp_path / "run_b" / "gt.csv"
    mf_b = tmp_path / "run_b" / "manifest.json"
    bkp_b = tmp_path / "run_b" / "backups"

    run_initialization_pipeline(
        database_url=db_b_url,
        ground_truth_path=gt_b,
        manifest_path=mf_b,
        backup_dir=bkp_b,
        history_days=30,
    )
    manifest_a = json.loads(mf_a.read_text(encoding="utf-8"))
    manifest_b = json.loads(mf_b.read_text(encoding="utf-8"))
    assert manifest_a["dataset"] == manifest_b["dataset"]
    assert gt_b.read_bytes() == raw_a


def test_backup_failure_removes_invalid_backup_file_only(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify backup integrity failure deletes only the invalid backup and leaves source DB intact."""
    db_path, db_url = _disposable_urls(tmp_path, "src_for_bkp.db")
    command.upgrade(build_alembic_config(db_url), "0001_initial_schema")
    pre_sha = hashlib.sha256(db_path.read_bytes()).hexdigest()
    bkp_dir = tmp_path / "bkp_invalid"

    real_connect = sqlite3.connect

    class _FakeCorruptVerifyConn:
        def __init__(self, inner: sqlite3.Connection) -> None:
            self._inner = inner

        def execute(self, sql: str, *args, **kwargs):
            if "integrity_check" in sql.lower():
                class _Cursor:
                    @staticmethod
                    def fetchone():
                        return ("corrupt page 1",)
                return _Cursor()
            return self._inner.execute(sql, *args, **kwargs)

        def close(self) -> None:
            self._inner.close()

    def _spy_connect_bad_backup(target, *args, **kwargs):
        conn = real_connect(target, *args, **kwargs)
        if kwargs.get("uri") and "mode=ro" in str(target) and str(bkp_dir.as_posix()) in str(target):
            return _FakeCorruptVerifyConn(conn)
        return conn

    monkeypatch.setattr(pipeline_mod.sqlite3, "connect", _spy_connect_bad_backup)
    with pytest.raises(RuntimeError, match="Backup integrity_check failed"):
        backup_sqlite_database(db_path, bkp_dir, label="bad")
    monkeypatch.undo()

    # Invalid backup must have been deleted while source DB remains untouched
    assert list(bkp_dir.glob("*.db")) == []
    assert hashlib.sha256(db_path.read_bytes()).hexdigest() == pre_sha


def test_verify_distinguishes_immutable_baseline_from_live_operational_changes(
    tmp_path: Path,
) -> None:
    """Verify exact_seed on T=0 DBs, live_operational on legitimate post-seed drafts/receipts, and failure on immutable tamper."""
    _, db_url = _disposable_urls(tmp_path, "live_ops.db")
    gt_path = tmp_path / "gt_live.csv"
    mf_path = tmp_path / "mf_live.json"
    bkp_dir = tmp_path / "bkp_live"

    command.upgrade(build_alembic_config(db_url), "head")
    run_initialization_pipeline(
        database_url=db_url,
        ground_truth_path=gt_path,
        manifest_path=mf_path,
        backup_dir=bkp_dir,
        history_days=30,
    )
    sim = run_simulation(history_days=30)

    # 1. Freshly seeded DB verifies as exact_seed
    exact_report = verify_initialized_environment(
        database_url=db_url,
        manifest_path=mf_path,
        ground_truth_path=gt_path,
        sim=sim,
    )
    assert exact_report.verified is True
    assert exact_report.verification_mode == "exact_seed"
    assert exact_report.post_seed_deltas == {}
    assert exact_report.immutable_baseline_fingerprint is not None

    # 2. Simulate legitimate operational workflow mutations (new draft + activity log + ledger tx)
    eng = create_db_engine(db_url)
    try:
        with eng.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO procurement_draft_items "
                    "(facility_id, medicine_id, source_facility_id, action_type, recommended_units, draft_units, status, updated_at) "
                    "VALUES ('phc-04', 'ins', NULL, 'purchase', 120, 150, 'draft', '2026-06-26 12:05:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO activity_logs "
                    "(event_type, title, detail, facility_id, medicine_id, created_at) "
                    "VALUES ('draft_created', 'Procurement draft added', '150 units Insulin', 'phc-04', 'ins', '2026-06-26 12:05:00')"
                )
            )
    finally:
        eng.dispose()

    # Live operational verification succeeds and preserves both saved records + immutable baseline
    live_report = verify_initialized_environment(
        database_url=db_url,
        manifest_path=mf_path,
        ground_truth_path=gt_path,
        sim=sim,
    )
    assert live_report.verified is True
    assert live_report.verification_mode == "live_operational"
    assert live_report.post_seed_deltas == {"procurement_draft_items": 1, "activity_logs": 1}
    assert live_report.immutable_baseline_fingerprint == exact_report.immutable_baseline_fingerprint

    # Strict seed-only mode rejects post-seed drift cleanly
    with pytest.raises(RuntimeError, match="Strict seed parity check failed"):
        verify_initialized_environment(
            database_url=db_url,
            manifest_path=mf_path,
            ground_truth_path=gt_path,
            sim=sim,
            strict_seed_only=True,
        )

    # 3. Immutable baseline tampering (reference facility mutation) MUST still fail
    eng2 = create_db_engine(db_url)
    try:
        with eng2.begin() as conn:
            conn.execute(
                text(
                    "UPDATE facilities SET name = 'Tampered Facility Name' "
                    "WHERE id = 'phc-01'"
                )
            )
    finally:
        eng2.dispose()

    with pytest.raises(RuntimeError, match="Immutable baseline fingerprint mismatch"):
        verify_initialized_environment(
            database_url=db_url,
            manifest_path=mf_path,
            ground_truth_path=gt_path,
            sim=sim,
        )
