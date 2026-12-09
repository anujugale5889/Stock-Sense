"""Phase 2 offline synthetic dataset pipeline and safe SQLite initialization.

Provides non-destructive database verification, pre-migration SQLite online
backups, Alembic upgrades, deterministic operational seeding, isolated CSV
ground-truth persistence, dataset manifests, and cross-resource artifact recovery.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from typing import Any

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
import pandas as pd
from sqlalchemy import Engine, create_engine, event
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import BACKEND_DIR, settings
from app.data_gen.fingerprint import (
    IMMUTABLE_TABLE_NAMES,
    OPERATIONAL_TABLE_MODELS,
    compute_immutable_db_fingerprint,
    compute_models_db_fingerprint,
    compute_models_sim_fingerprint,
    compute_operational_db_fingerprint,
    compute_simulation_fingerprint,
    compute_simulation_immutable_fingerprint,
    compute_simulation_tables_fingerprint,
    normalize_canonical_value,
)
from app.data_gen.simulator import SimulationResult, run_simulation
from app.db.base import Base
from app.db.models import (
    ActivityLog,
    DailyConsumption,
    Facility,
    InventoryBatch,
    InventoryTransaction,
    Medicine,
    ProcurementDraftItem,
    PurchaseOrder,
    StockoutEvent,
    StockTransfer,
    Supplier,
    query_physical_stock,
    query_usable_stock,
)
from app.db.session import create_db_engine

GROUND_TRUTH_FILENAME = "synthetic_ground_truth.csv"
MANIFEST_FILENAME = "dataset_manifest.json"
GROUND_TRUTH_COLUMNS = [
    "facility_id",
    "medicine_id",
    "date",
    "facility_type",
    "latent_true_demand",
    "was_stockout",
    "simulated_unmet_units",
]
FORBIDDEN_SQLITE_COLUMNS = {
    "latent_true_demand",
    "simulated_unmet_units",
    "scheduled_delivery_date",
}


@dataclass(frozen=True)
class DatabaseInspection:
    """Read-only inspection summary of a SQLite database before mutation."""

    database_url: str
    db_path: Path
    integrity_ok: bool
    tables: frozenset[str]
    current_revision: str | None
    head_revision: str
    table_counts: dict[str, int]
    quarantined_batches_count: int
    metadata_diff_count: int | None


@dataclass(frozen=True)
class MigrationOutcome:
    """Result of verifying or migrating a SQLite database to Alembic head."""

    action: str  # "already_at_head" | "upgraded"
    previous_revision: str | None
    current_revision: str
    backup_path: Path | None


@dataclass(frozen=True)
class SeedingOutcome:
    """Result of idempotent operational database seeding."""

    action: str  # "seeded" | "already_seeded"
    operational_tables_fingerprint: str
    row_counts: dict[str, int]


@dataclass(frozen=True)
class VerificationReport:
    """Full cross-resource verification summary across DB, CSV, and manifest."""

    verified: bool
    schema_revision: str
    operational_tables_fingerprint: str
    simulation_fingerprint: str
    ground_truth_sha256: str
    ground_truth_rows: int
    row_counts: dict[str, int]
    verification_mode: str = "exact_seed"
    immutable_baseline_fingerprint: str | None = None
    post_seed_deltas: dict[str, int] | None = None
    inventory_transaction_count: int = 0


@dataclass(frozen=True)
class PipelineReport:
    """End-to-end execution result of the Phase 2 initialization pipeline."""

    status: str  # "initialized" | "recovered_artifacts" | "already_initialized"
    verification_status: str  # "complete" | "incomplete"
    migration: MigrationOutcome
    seeding: SeedingOutcome
    verification: VerificationReport
    ground_truth_path: Path
    manifest_path: Path
    recovered_ground_truth: bool
    recovered_manifest: bool


def build_alembic_config(database_url: str) -> Config:
    """Construct an Alembic Config bound to the provided SQLite database URL."""
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", database_url)
    return cfg


def _resolve_sqlite_file_path(database_url: str) -> Path:
    """Extract and validate a concrete file path from a file-backed SQLite URL."""
    url = make_url(database_url)
    if not url.drivername.startswith("sqlite"):
        raise ValueError(f"Only sqlite URLs are supported by this pipeline; got {database_url}")
    if not url.database or url.database == ":memory:" or url.database.startswith("file:"):
        raise ValueError(f"Pipeline requires a file-backed SQLite database; got {database_url}")
    return Path(url.database).expanduser().resolve()


def create_readonly_db_engine(database_url: str) -> Engine:
    """Create a strictly read-only SQLAlchemy Engine using SQLite URI mode=ro."""
    db_path = _resolve_sqlite_file_path(database_url)
    if not db_path.exists():
        raise FileNotFoundError(f"SQLite database does not exist at {db_path}.")
    ro_uri = f"file:{db_path.as_posix()}?mode=ro"
    ro_engine = create_engine(
        "sqlite://",
        creator=lambda: sqlite3.connect(ro_uri, uri=True, check_same_thread=False),
        future=True,
    )

    @event.listens_for(ro_engine, "connect")
    def _configure_readonly_connection(dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA query_only=ON")
        cursor.close()

    return ro_engine


def _relative_artifact_label(path: Path) -> str:
    """Format a path relative to BACKEND_DIR when inside it to avoid leaking local dirs."""
    resolved = path.resolve()
    try:
        return resolved.relative_to(BACKEND_DIR.resolve()).as_posix()
    except ValueError:
        return resolved.name


def inspect_database_state(database_url: str) -> DatabaseInspection:
    """Inspect an existing SQLite database without altering schema or data."""
    db_path = _resolve_sqlite_file_path(database_url)
    if not db_path.exists():
        raise FileNotFoundError(
            f"SQLite database does not exist at {db_path}. Refusing to initialize an untracked path."
        )

    cfg = build_alembic_config(database_url)
    script_dir = ScriptDirectory.from_config(cfg)
    heads = script_dir.get_heads()
    if len(heads) != 1:
        raise RuntimeError(f"Expected a single Alembic head revision, found: {heads}")
    head_revision = heads[0]

    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    try:
        integrity_row = conn.execute("PRAGMA integrity_check").fetchone()
        integrity_ok = integrity_row is not None and str(integrity_row[0]).lower() == "ok"
        if not integrity_ok:
            raise RuntimeError(f"SQLite integrity_check failed on {db_path}: {integrity_row}")

        tables = frozenset(
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        )
        current_revision: str | None = None
        if "alembic_version" in tables:
            rev_rows = conn.execute("SELECT version_num FROM alembic_version").fetchall()
            if len(rev_rows) > 1:
                raise RuntimeError(
                    f"Unexpected multiple rows in alembic_version: {[r[0] for r in rev_rows]}"
                )
            if len(rev_rows) == 1:
                current_revision = str(rev_rows[0][0])
                try:
                    rev_obj = script_dir.get_revision(current_revision)
                except Exception as exc:
                    raise RuntimeError(
                        f"Unexpected Alembic revision {current_revision!r} not found in migration history."
                    ) from exc
                if rev_obj is None:
                    raise RuntimeError(
                        f"Unexpected Alembic revision {current_revision!r} not found in migration history."
                    )

        table_counts: dict[str, int] = {}
        for model_cls in OPERATIONAL_TABLE_MODELS:
            tname = model_cls.__tablename__
            if tname in tables:
                table_counts[tname] = int(
                    conn.execute(f'SELECT COUNT(*) FROM "{tname}"').fetchone()[0]
                )
            else:
                table_counts[tname] = 0

        quarantined_batches_count = 0
        if "inventory_batches" in tables:
            quarantined_batches_count = int(
                conn.execute(
                    "SELECT COUNT(*) FROM inventory_batches WHERE status = 'quarantined'"
                ).fetchone()[0]
            )
    finally:
        conn.close()

    metadata_diff_count: int | None = None
    if current_revision == head_revision:
        ro_engine = create_readonly_db_engine(database_url)
        try:
            with ro_engine.connect() as sa_conn:
                mc = MigrationContext.configure(sa_conn)
                diff = compare_metadata(mc, Base.metadata)
                metadata_diff_count = len(diff)
        finally:
            ro_engine.dispose()

    return DatabaseInspection(
        database_url=database_url,
        db_path=db_path,
        integrity_ok=integrity_ok,
        tables=tables,
        current_revision=current_revision,
        head_revision=head_revision,
        table_counts=table_counts,
        quarantined_batches_count=quarantined_batches_count,
        metadata_diff_count=metadata_diff_count,
    )


def backup_sqlite_database(db_path: Path, backup_dir: Path, label: str = "pre_0002") -> Path:
    """Create and integrity-verify a consistent SQLite online backup before migration."""
    if not db_path.exists():
        raise FileNotFoundError(f"Cannot back up missing SQLite file: {db_path}")

    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_path = (backup_dir / f"{db_path.stem}_{label}_{stamp}.db").resolve()
    suffix = 1
    while backup_path.exists():
        backup_path = (backup_dir / f"{db_path.stem}_{label}_{stamp}_{suffix}.db").resolve()
        suffix += 1

    src_conn = sqlite3.connect(str(db_path))
    dst_conn = sqlite3.connect(str(backup_path))
    try:
        src_conn.execute("PRAGMA query_only=ON")
        src_conn.backup(dst_conn)
        dst_conn.commit()
    except Exception:
        dst_conn.close()
        src_conn.close()
        backup_path.unlink(missing_ok=True)
        raise
    else:
        dst_conn.close()
        src_conn.close()

    integrity_val: Any = None
    verify_conn = sqlite3.connect(f"file:{backup_path.as_posix()}?mode=ro", uri=True)
    try:
        res = verify_conn.execute("PRAGMA integrity_check").fetchone()
        integrity_val = res[0] if res is not None else None
    finally:
        verify_conn.close()

    if integrity_val is None or str(integrity_val).lower() != "ok":
        backup_path.unlink(missing_ok=True)
        raise RuntimeError(f"Backup integrity_check failed for {backup_path}: {integrity_val}")

    return backup_path


def ensure_database_at_head(database_url: str, backup_dir: Path) -> MigrationOutcome:
    """Safely verify or upgrade a SQLite database to Alembic head, preserving pre-migration backup."""
    inspection = inspect_database_state(database_url)
    expected_tables = {m.__tablename__ for m in OPERATIONAL_TABLE_MODELS}

    if inspection.current_revision is None:
        populated = {k: v for k, v in inspection.table_counts.items() if v > 0}
        if populated or (expected_tables & inspection.tables):
            raise RuntimeError(
                "Database contains unversioned tables or data without alembic_version. "
                f"Existing counts: {populated}"
            )

    if inspection.current_revision == inspection.head_revision:
        if not expected_tables.issubset(inspection.tables):
            raise RuntimeError(
                f"Database reports head {inspection.head_revision} but is missing tables: "
                f"{sorted(expected_tables - inspection.tables)}"
            )
        if inspection.metadata_diff_count != 0:
            raise RuntimeError(
                f"Schema drift detected against ORM metadata (diff_count={inspection.metadata_diff_count})."
            )
        return MigrationOutcome(
            action="already_at_head",
            previous_revision=inspection.current_revision,
            current_revision=inspection.head_revision,
            backup_path=None,
        )

    backup_path = backup_sqlite_database(
        inspection.db_path,
        backup_dir,
        label=f"pre_{inspection.head_revision}",
    )

    cfg = build_alembic_config(database_url)
    try:
        command.upgrade(cfg, "head")
    except Exception as exc:
        raise RuntimeError(
            f"Alembic upgrade from {inspection.current_revision!r} to {inspection.head_revision!r} "
            f"failed: {exc}. Database was NOT deleted, downgraded, or overwritten; "
            f"verified pre-migration backup preserved at {backup_path}."
        ) from exc

    post = inspect_database_state(database_url)
    if post.current_revision != post.head_revision:
        raise RuntimeError(
            f"Post-upgrade revision mismatch: expected {post.head_revision}, got {post.current_revision}. "
            f"Backup preserved at {backup_path}."
        )
    if post.metadata_diff_count != 0:
        raise RuntimeError(
            f"Post-upgrade schema drift detected (diff_count={post.metadata_diff_count}). "
            f"Backup preserved at {backup_path}."
        )

    return MigrationOutcome(
        action="upgraded",
        previous_revision=inspection.current_revision,
        current_revision=post.head_revision,
        backup_path=backup_path,
    )


def validate_simulation_result(sim: SimulationResult) -> None:
    """Validate all in-memory simulation reconciliation, conservation, and tie-out invariants."""
    counts = sim.table_counts()
    if counts["facilities"] != 5 or counts["suppliers"] != 3 or counts["medicines"] != 6:
        raise RuntimeError(f"Unexpected static master counts in simulation: {counts}")

    expected_daily = 30 * sim.history_days
    if counts["daily_consumption"] != expected_daily:
        raise RuntimeError(
            f"Expected {expected_daily} daily_consumption rows, found {counts['daily_consumption']}"
        )

    # Daily continuity, reconciliation, depot zero dispensing, and PO receipts per key
    by_series: dict[tuple[str, str], list[dict[str, Any]]] = {}
    receipts_by_key: dict[tuple[str, str, Any], int] = {}
    for row in sim.daily_consumption:
        expected_closing = (
            row["opening_stock"]
            + row["receipts"]
            + row["transfers_in"]
            + row["adjustment_gains"]
            - row["units_dispensed"]
            - row["transfers_out"]
            - row["adjustment_losses"]
        )
        if row["closing_stock"] != expected_closing:
            raise RuntimeError(f"Daily reconciliation mismatch in row {row['id']}")
        if not (0 <= row["usable_closing_stock"] <= row["closing_stock"]):
            raise RuntimeError(f"Invalid usable_closing_stock in row {row['id']}")
        if row["facility_id"] == "depot-01" and row["units_dispensed"] != 0:
            raise RuntimeError(f"Depot dispensing must be 0; found {row['units_dispensed']}")
        if row["receipts"] > 0:
            rk = (row["facility_id"], row["medicine_id"], row["date"])
            receipts_by_key[rk] = receipts_by_key.get(rk, 0) + int(row["receipts"])
        by_series.setdefault((row["facility_id"], row["medicine_id"]), []).append(row)

    if len(by_series) != 30:
        raise RuntimeError(f"Expected 30 facility-medicine series, found {len(by_series)}")
    for key, series_rows in by_series.items():
        series_rows.sort(key=lambda r: r["date"])
        if len(series_rows) != sim.history_days:
            raise RuntimeError(f"Series {key} length {len(series_rows)} != {sim.history_days}")
        for idx in range(1, len(series_rows)):
            if series_rows[idx]["opening_stock"] != series_rows[idx - 1]["closing_stock"]:
                raise RuntimeError(f"Opening/closing continuity break in {key} at idx={idx}")

    # Strict per-key PO-to-receipt reconciliation
    batches_by_id = {b["id"]: b for b in sim.inventory_batches}
    delivered_po_by_key: dict[tuple[str, str, Any], int] = {}
    seen_batches: set[int] = set()
    for po in sim.purchase_orders:
        if po["status"] == "delivered":
            bid = po["received_batch_id"]
            if bid is None or bid in seen_batches or bid not in batches_by_id:
                raise RuntimeError(f"Invalid received_batch_id on delivered PO {po['order_number']}")
            seen_batches.add(bid)
            batch = batches_by_id[bid]
            if (
                batch["facility_id"] != po["facility_id"]
                or batch["medicine_id"] != po["medicine_id"]
                or po["actual_delivery_date"] != batch["received_date"]
                or po["quantity_delivered"] != po["quantity_ordered"]
            ):
                raise RuntimeError(f"PO batch tie-out mismatch on {po['order_number']}")
            pk = (po["facility_id"], po["medicine_id"], po["actual_delivery_date"])
            delivered_po_by_key[pk] = delivered_po_by_key.get(pk, 0) + int(
                po["quantity_delivered"] or 0
            )
    if receipts_by_key != delivered_po_by_key:
        raise RuntimeError("PO receipt totals do not reconcile per (facility_id, medicine_id, date).")

    # Global network conservation invariant
    total_receipts = sum(r["receipts"] for r in sim.daily_consumption)
    total_gains = sum(r["adjustment_gains"] for r in sim.daily_consumption)
    total_dispensed = sum(r["units_dispensed"] for r in sim.daily_consumption)
    total_losses = sum(r["adjustment_losses"] for r in sim.daily_consumption)
    final_closing = sum(
        r["closing_stock"] for r in sim.daily_consumption if r["date"] == sim.snapshot_date
    )
    in_transit = sum(t["quantity"] for t in sim.stock_transfers if t["status"] == "in_transit")
    lhs = sim.initial_physical_stock_total + total_receipts + total_gains - total_dispensed - total_losses
    rhs = final_closing + in_transit
    if lhs != rhs:
        raise RuntimeError(f"Network stock conservation failed: {lhs} != {rhs}")

    # Transfer reservation tie-out
    reserved_by_batch: dict[int, int] = {}
    for tr in sim.stock_transfers:
        if tr["quantity"] <= 0 or tr["source_facility_id"] == tr["target_facility_id"]:
            raise RuntimeError(f"Invalid stock_transfer row id={tr['id']}")
        if tr["status"] == "authorised" and tr["source_batch_id"] is not None:
            reserved_by_batch[tr["source_batch_id"]] = (
                reserved_by_batch.get(tr["source_batch_id"], 0) + tr["quantity"]
            )
    for b in sim.inventory_batches:
        if b["quantity_reserved"] != reserved_by_batch.get(b["id"], 0):
            raise RuntimeError(f"Reservation mismatch on batch id={b['id']}")

    # Stockout events and draft bounds
    allowed_causes = {
        "demand_spike",
        "supplier_delay",
        "expiry_writeoff",
        "under_order",
        "depot_shortage",
        "insufficient_evidence",
    }
    for ev in sim.stockout_events:
        if ev["cause"] not in allowed_causes or ev["stockout_days"] < 1:
            raise RuntimeError(f"Invalid stockout_event id={ev['id']}")
    for dr in sim.procurement_draft_items:
        if dr["recommended_units"] < 0 or not (1 <= dr["draft_units"] <= 999_999):
            raise RuntimeError(f"Invalid procurement_draft_item id={dr['id']}")

    # Ground-truth DataFrame shape check
    gt = sim.ground_truth_df
    if list(gt.columns) != GROUND_TRUTH_COLUMNS:
        raise RuntimeError(f"Unexpected ground_truth columns: {list(gt.columns)}")
    phc_count = sum(1 for f in sim.facilities if f["facility_type"] == "phc")
    expected_gt_rows = phc_count * counts["medicines"] * sim.history_days
    if len(gt) != expected_gt_rows:
        raise RuntimeError(f"Expected {expected_gt_rows} ground-truth rows, got {len(gt)}")


def _db_table_counts(session: Session) -> dict[str, int]:
    """Query exact current row counts across all 10 operational ORM tables."""
    return {
        model_cls.__tablename__: int(
            session.scalar(text(f'SELECT COUNT(*) FROM "{model_cls.__tablename__}"')) or 0
        )
        for model_cls in OPERATIONAL_TABLE_MODELS
    }


def _topological_facilities(facilities_rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Order facilities so parent rows (parent_facility_id=None) insert before children."""
    roots = [f for f in facilities_rows if f["parent_facility_id"] is None]
    children = [f for f in facilities_rows if f["parent_facility_id"] is not None]
    return [*roots, *children]


def _verify_snapshot_stock_parity(session: Session, sim: SimulationResult) -> None:
    """Verify SQLite physical/usable stock queries tie out with snapshot DailyConsumption rows."""
    snapshot_rows = session.scalars(
        select(DailyConsumption).where(DailyConsumption.date == sim.snapshot_date)
    ).all()
    if len(snapshot_rows) != 30:
        raise RuntimeError(f"Expected 30 snapshot DailyConsumption rows, found {len(snapshot_rows)}")
    for row in snapshot_rows:
        phys = query_physical_stock(
            session,
            facility_id=row.facility_id,
            medicine_id=row.medicine_id,
            reference_date=sim.snapshot_date,
        )
        usable = query_usable_stock(
            session,
            facility_id=row.facility_id,
            medicine_id=row.medicine_id,
            reference_date=sim.snapshot_date,
        )
        if phys != row.closing_stock or usable != row.usable_closing_stock:
            raise RuntimeError(
                f"Snapshot stock query parity failed for ({row.facility_id}, {row.medicine_id}): "
                f"db=({phys}, {usable}) vs daily=({row.closing_stock}, {row.usable_closing_stock})"
            )


def _assert_no_forbidden_sqlite_fields(session: Session) -> None:
    """Confirm SQLite tables contain zero ground-truth or hidden scheduling columns."""
    conn = session.connection()
    insp = sa_inspect(conn)
    table_names = set(insp.get_table_names())
    if "synthetic_ground_truth" in table_names or "ground_truth" in table_names:
        raise RuntimeError("Forbidden ground-truth table detected inside operational SQLite DB.")
    for tname in table_names:
        cols = {col["name"] for col in insp.get_columns(tname)}
        leaked = FORBIDDEN_SQLITE_COLUMNS & cols
        if leaked:
            raise RuntimeError(f"Forbidden column(s) {sorted(leaked)} found in table {tname}.")


def seed_operational_database(session: Session, sim: SimulationResult) -> SeedingOutcome:
    """Idempotently seed all 10 operational SQLite tables inside one atomic transaction."""
    expected_counts = sim.table_counts()
    expected_fp = compute_simulation_tables_fingerprint(sim)

    existing_counts = _db_table_counts(session)
    total_existing = sum(existing_counts.values())

    if total_existing > 0:
        actual_fp = compute_operational_db_fingerprint(session)
        if existing_counts == expected_counts and actual_fp == expected_fp:
            return SeedingOutcome(
                action="already_seeded",
                operational_tables_fingerprint=actual_fp,
                row_counts=existing_counts,
            )
        raise RuntimeError(
            "Database already contains existing operational records that do not match the expected "
            f"dataset fingerprint; refusing destructive reset or duplicate insert. "
            f"existing_counts={existing_counts}, expected_counts={expected_counts}, "
            f"actual_fp={actual_fp}, expected_fp={expected_fp}"
        )

    records = sim.records_by_table()
    # Start a single atomic transaction only after read-only emptiness check
    if session.in_transaction():
        session.rollback()

    with session.begin():
        session.add_all([Supplier(**row) for row in records["suppliers"]])
        session.flush()

        ordered_facilities = _topological_facilities(records["facilities"])
        roots = [f for f in ordered_facilities if f["parent_facility_id"] is None]
        children = [f for f in ordered_facilities if f["parent_facility_id"] is not None]
        session.add_all([Facility(**row) for row in roots])
        session.flush()
        session.add_all([Facility(**row) for row in children])
        session.flush()

        session.add_all([Medicine(**row) for row in records["medicines"]])
        session.flush()

        session.add_all([InventoryBatch(**row) for row in records["inventory_batches"]])
        session.flush()

        session.add_all([PurchaseOrder(**row) for row in records["purchase_orders"]])
        session.add_all([StockTransfer(**row) for row in records["stock_transfers"]])
        session.add_all([DailyConsumption(**row) for row in records["daily_consumption"]])
        session.add_all([StockoutEvent(**row) for row in records["stockout_events"]])
        session.add_all([ProcurementDraftItem(**row) for row in records["procurement_draft_items"]])
        session.add_all([ActivityLog(**row) for row in records["activity_logs"]])
        session.flush()

        fk_violations = session.execute(text("PRAGMA foreign_key_check")).fetchall()
        if fk_violations:
            raise RuntimeError(f"SQLite foreign_key_check failed before commit: {fk_violations}")

        actual_counts = _db_table_counts(session)
        if actual_counts != expected_counts:
            raise RuntimeError(
                f"Inserted row count mismatch: actual={actual_counts} vs expected={expected_counts}"
            )

        actual_fp = compute_operational_db_fingerprint(session)
        if actual_fp != expected_fp:
            raise RuntimeError(
                f"Pre-commit DB fingerprint mismatch: actual={actual_fp} vs expected={expected_fp}"
            )

        _verify_snapshot_stock_parity(session, sim)
        _assert_no_forbidden_sqlite_fields(session)

    return SeedingOutcome(
        action="seeded",
        operational_tables_fingerprint=expected_fp,
        row_counts=expected_counts,
    )


def _atomic_write_bytes(target_path: Path, payload: bytes) -> None:
    """Atomically write bytes via a sibling temp file, fsync, and os.replace."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target_path.name}.", suffix=".tmp", dir=target_path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target_path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def canonical_ground_truth_bytes(sim: SimulationResult) -> tuple[bytes, int]:
    """Serialize ground_truth_df to deterministic UTF-8 LF CSV bytes and row count."""
    gt_sorted = sim.ground_truth_df.loc[:, GROUND_TRUTH_COLUMNS].sort_values(
        by=["facility_id", "medicine_id", "date"],
        kind="mergesort",
    )
    csv_text = gt_sorted.to_csv(index=False, lineterminator="\n")
    return csv_text.encode("utf-8"), len(gt_sorted)


def verify_ground_truth_artifact(
    path: Path,
    *,
    expected_sha256: str,
    expected_rows: int,
) -> tuple[str, int]:
    """Validate an existing ground-truth CSV artifact against SHA-256, schema, and row count."""
    if not path.exists():
        raise FileNotFoundError(f"Ground-truth artifact missing: {path}")

    raw = path.read_bytes()
    actual_sha = hashlib.sha256(raw).hexdigest()
    if actual_sha != expected_sha256:
        raise RuntimeError(
            f"Ground-truth CSV SHA-256 mismatch at {path}: {actual_sha} != {expected_sha256}"
        )

    df = pd.read_csv(path)
    if list(df.columns) != GROUND_TRUTH_COLUMNS:
        raise RuntimeError(f"Ground-truth CSV columns mismatch: {list(df.columns)}")
    if len(df) != expected_rows:
        raise RuntimeError(f"Ground-truth CSV row count mismatch: {len(df)} != {expected_rows}")
    if df.isna().any().any():
        raise RuntimeError("Ground-truth CSV contains unexpected NULL/NaN values.")
    if (df["latent_true_demand"] < 0).any() or (df["simulated_unmet_units"] < 0).any():
        raise RuntimeError("Ground-truth CSV contains negative demand/unmet values.")

    return actual_sha, len(df)


def write_ground_truth_artifact(sim: SimulationResult, output_path: Path) -> tuple[Path, str, int]:
    """Write deterministic UTF-8 LF ground-truth CSV outside SQLite and verify immediately."""
    csv_bytes, row_count = canonical_ground_truth_bytes(sim)
    expected_sha = hashlib.sha256(csv_bytes).hexdigest()
    _atomic_write_bytes(output_path, csv_bytes)
    verify_ground_truth_artifact(
        output_path,
        expected_sha256=expected_sha,
        expected_rows=row_count,
    )
    return output_path, expected_sha, row_count


def build_deterministic_manifest_dataset_section(
    sim: SimulationResult,
    *,
    dataset_name: str,
    dataset_version: str,
    schema_revision: str,
    ground_truth_sha256: str,
    ground_truth_rows: int,
) -> dict[str, Any]:
    """Build the strictly deterministic `dataset` portion of the reproducibility manifest."""
    row_counts = dict(sim.table_counts())
    row_counts["ground_truth_rows"] = ground_truth_rows
    return {
        "dataset_name": dataset_name,
        "dataset_version": dataset_version,
        "catalog_version": sim.catalog_version,
        "simulator_version": sim.simulator_version,
        "schema_revision": schema_revision,
        "seed": sim.seed,
        "snapshot_date": normalize_canonical_value(sim.snapshot_date),
        "history_window": {
            "start_date": normalize_canonical_value(sim.history_start_date),
            "end_date": normalize_canonical_value(sim.history_end_date),
            "days": sim.history_days,
        },
        "row_counts": row_counts,
        "fingerprints": {
            "simulation_fingerprint": compute_simulation_fingerprint(sim),
            "operational_tables_fingerprint": compute_simulation_tables_fingerprint(sim),
            "ground_truth_fingerprint": ground_truth_sha256,
        },
    }


def write_dataset_manifest(
    manifest_path: Path,
    *,
    dataset_section: dict[str, Any],
    ground_truth_path: Path,
    db_path: Path,
    verification_status: str,
) -> Path:
    """Atomically persist dataset_manifest.json separating deterministic data from metadata."""
    payload = {
        "dataset": dataset_section,
        "generation_metadata": {
            "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "ground_truth_artifact": _relative_artifact_label(ground_truth_path),
            "database_file": _relative_artifact_label(db_path),
            "verification_status": verification_status,
        },
    }
    raw = (json.dumps(payload, indent=2, sort_keys=False, ensure_ascii=False) + "\n").encode("utf-8")
    _atomic_write_bytes(manifest_path, raw)
    return manifest_path


def _is_valid_manifest_on_disk(
    manifest_path: Path,
    *,
    expected_dataset_section: dict[str, Any],
    require_complete: bool = True,
) -> tuple[bool, str | None]:
    """Return (is_valid, reason_if_invalid) for an existing manifest file."""
    if not manifest_path.exists():
        return False, "manifest missing"
    try:
        loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return False, f"manifest unreadable/invalid JSON: {exc}"
    if not isinstance(loaded, dict):
        return False, "manifest top-level must be JSON object"
    loaded_dataset = loaded.get("dataset")
    if not isinstance(loaded_dataset, dict):
        return False, "manifest dataset section missing"
    # Preserve compatibility with manifests written at 0002 before additive 0003 ledger upgrade
    if loaded_dataset != expected_dataset_section:
        normalized_loaded = dict(loaded_dataset)
        normalized_expected = dict(expected_dataset_section)
        allowed_seed_revs = {
            "0002_step2b_observability_refinements",
            "0003_operational_inventory_ledger",
        }
        if (
            normalized_loaded.get("schema_revision") in allowed_seed_revs
            and normalized_expected.get("schema_revision") in allowed_seed_revs
        ):
            normalized_loaded["schema_revision"] = normalized_expected["schema_revision"]
        if normalized_loaded != normalized_expected:
            return False, "manifest dataset section mismatch"
    meta = loaded.get("generation_metadata")
    if not isinstance(meta, dict):
        return False, "manifest generation_metadata missing"
    if require_complete and meta.get("verification_status") != "complete":
        return False, f"manifest verification_status={meta.get('verification_status')!r}"
    return True, None


def default_ground_truth_path() -> Path:
    """Return the default isolated ground-truth CSV path outside SQLite."""
    return (settings.data_dir / "ground_truth" / GROUND_TRUTH_FILENAME).resolve()


def default_manifest_path() -> Path:
    """Return the default dataset reproducibility manifest path."""
    return (settings.data_dir / MANIFEST_FILENAME).resolve()


def _verify_mutable_workflow_integrity(session: Session) -> None:
    """Validate SQLite integrity, foreign keys, and operational workflow invariants across mutable tables."""
    integ = session.execute(text("PRAGMA integrity_check")).scalar_one()
    if integ != "ok":
        raise RuntimeError(f"SQLite integrity check failed: {integ}")
    fk_violations = session.execute(text("PRAGMA foreign_key_check")).all()
    if fk_violations:
        raise RuntimeError(f"SQLite foreign key violations detected: {len(fk_violations)}")

    bad_batches = int(
        session.scalar(
            text(
                "SELECT COUNT(*) FROM inventory_batches "
                "WHERE quantity_on_hand < 0 OR quantity_reserved < 0 "
                "OR quantity_reserved > quantity_on_hand "
                "OR status NOT IN ('active', 'quarantined', 'expired', 'depleted')"
            )
        )
        or 0
    )
    if bad_batches:
        raise RuntimeError(f"Invalid inventory_batches constraint state: {bad_batches} row(s)")

    bad_txs = int(
        session.scalar(
            text(
                "SELECT COUNT(*) FROM inventory_transactions "
                "WHERE transaction_type NOT IN ('receipt', 'adjustment') "
                "OR batch_quantity_before < 0 OR batch_quantity_after < 0 "
                "OR (transaction_type = 'receipt' AND (quantity <= 0 OR batch_quantity_after != batch_quantity_before + quantity))"
            )
        )
        or 0
    )
    if bad_txs:
        raise RuntimeError(f"Invalid inventory_transactions ledger state: {bad_txs} row(s)")

    bad_drafts = int(
        session.scalar(
            text(
                "SELECT COUNT(*) FROM procurement_draft_items "
                "WHERE recommended_units < 0 OR draft_units <= 0 "
                "OR status NOT IN ('draft', 'submitted', 'discarded')"
            )
        )
        or 0
    )
    if bad_drafts:
        raise RuntimeError(f"Invalid procurement_draft_items state: {bad_drafts} row(s)")

    bad_transfers = int(
        session.scalar(
            text(
                "SELECT COUNT(*) FROM stock_transfers "
                "WHERE quantity <= 0 OR source_facility_id = target_facility_id "
                "OR status NOT IN ('recommended', 'authorised', 'in_transit', 'completed', 'rejected')"
            )
        )
        or 0
    )
    if bad_transfers:
        raise RuntimeError(f"Invalid stock_transfers state: {bad_transfers} row(s)")


def verify_initialized_environment(
    *,
    database_url: str,
    manifest_path: Path,
    ground_truth_path: Path,
    sim: SimulationResult | None = None,
    dataset_name: str = settings.dataset_name,
    dataset_version: str = settings.dataset_version,
    strict_seed_only: bool = False,
) -> VerificationReport:
    """Verify schema revision, immutable baseline fingerprint, mutable workflow integrity, GT CSV, and manifest."""
    inspection = inspect_database_state(database_url)
    if inspection.current_revision != inspection.head_revision:
        raise RuntimeError(
            f"Schema revision mismatch: expected {inspection.head_revision}, got {inspection.current_revision}"
        )
    if inspection.metadata_diff_count != 0:
        raise RuntimeError(f"ORM metadata drift detected: {inspection.metadata_diff_count}")

    if sim is None:
        sim = run_simulation(
            snapshot_date=settings.snapshot_date,
            history_days=settings.history_days,
            seed=settings.simulation_seed,
        )
    expected_counts = sim.table_counts()
    expected_tables_fp = compute_simulation_tables_fingerprint(sim)
    expected_immutable_fp = compute_simulation_immutable_fingerprint(sim)
    expected_sim_fp = compute_simulation_fingerprint(sim)
    expected_gt_bytes, expected_gt_rows = canonical_ground_truth_bytes(sim)
    expected_gt_sha = hashlib.sha256(expected_gt_bytes).hexdigest()

    ro_engine = create_readonly_db_engine(database_url)
    try:
        SessionFactory = sessionmaker(
            bind=ro_engine,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
        )
        with SessionFactory() as session:
            _assert_no_forbidden_sqlite_fields(session)
            db_counts = _db_table_counts(session)
            tx_count = int(
                session.scalar(text('SELECT COUNT(*) FROM "inventory_transactions"')) or 0
            )

            # 1. Immutable reference & historical baseline tables MUST always match seed 1:1
            immutable_db_counts = {k: db_counts[k] for k in IMMUTABLE_TABLE_NAMES}
            immutable_exp_counts = {k: expected_counts[k] for k in IMMUTABLE_TABLE_NAMES}
            if immutable_db_counts != immutable_exp_counts:
                raise RuntimeError(
                    f"Immutable baseline row count mismatch: {immutable_db_counts} != {immutable_exp_counts}"
                )
            immutable_db_fp = compute_immutable_db_fingerprint(session)
            if immutable_db_fp != expected_immutable_fp:
                raise RuntimeError(
                    f"Immutable baseline fingerprint mismatch: {immutable_db_fp} != {expected_immutable_fp}"
                )

            # 2. Mutable operational tables may grow through UI workflows, never shrink below seed
            deltas: dict[str, int] = {}
            for tbl, exp_n in expected_counts.items():
                if tbl in IMMUTABLE_TABLE_NAMES:
                    continue
                diff = db_counts[tbl] - exp_n
                if diff < 0:
                    raise RuntimeError(
                        f"Mutable table {tbl!r} lost seeded rows: {db_counts[tbl]} < {exp_n}"
                    )
                if diff > 0:
                    deltas[tbl] = diff

            db_fp = compute_operational_db_fingerprint(session)
            is_exact_seed = (
                db_counts == expected_counts
                and tx_count == 0
                and db_fp == expected_tables_fp
            )

            if is_exact_seed:
                _verify_snapshot_stock_parity(session, sim)
                verification_mode = "exact_seed"
            else:
                if strict_seed_only:
                    raise RuntimeError(
                        f"Strict seed parity check failed: counts={db_counts}, tx={tx_count}, db_fp={db_fp}"
                    )
                if deltas.get("activity_logs", 0) == 0:
                    if compute_models_db_fingerprint(session, (ActivityLog,)) != compute_models_sim_fingerprint(
                        sim, (ActivityLog,)
                    ):
                        raise RuntimeError("ActivityLog table fingerprint mismatch at seed row count.")
                _verify_mutable_workflow_integrity(session)
                verification_mode = "live_operational"
    finally:
        ro_engine.dispose()

    gt_sha, gt_rows = verify_ground_truth_artifact(
        ground_truth_path,
        expected_sha256=expected_gt_sha,
        expected_rows=expected_gt_rows,
    )

    expected_dataset = build_deterministic_manifest_dataset_section(
        sim,
        dataset_name=dataset_name,
        dataset_version=dataset_version,
        schema_revision=inspection.head_revision,
        ground_truth_sha256=gt_sha,
        ground_truth_rows=gt_rows,
    )
    ok_manifest, reason = _is_valid_manifest_on_disk(
        manifest_path,
        expected_dataset_section=expected_dataset,
        require_complete=True,
    )
    if not ok_manifest:
        raise RuntimeError(f"Manifest verification failed: {reason}")

    return VerificationReport(
        verified=True,
        schema_revision=inspection.head_revision,
        operational_tables_fingerprint=db_fp,
        simulation_fingerprint=expected_sim_fp,
        ground_truth_sha256=gt_sha,
        ground_truth_rows=gt_rows,
        row_counts=db_counts,
        verification_mode=verification_mode,
        immutable_baseline_fingerprint=immutable_db_fp,
        post_seed_deltas=deltas,
        inventory_transaction_count=tx_count,
    )


def _best_effort_mark_incomplete_manifest(
    manifest_path: Path,
    *,
    sim: SimulationResult,
    dataset_name: str,
    dataset_version: str,
    schema_revision: str,
    ground_truth_path: Path,
    db_path: Path,
    ground_truth_sha256: str | None,
    ground_truth_rows: int,
) -> None:
    """Attempt to mark manifest incomplete when cross-resource artifact persistence fails."""
    placeholder_section = build_deterministic_manifest_dataset_section(
        sim,
        dataset_name=dataset_name,
        dataset_version=dataset_version,
        schema_revision=schema_revision,
        ground_truth_sha256=ground_truth_sha256 or "INCOMPLETE",
        ground_truth_rows=ground_truth_rows,
    )
    try:
        write_dataset_manifest(
            manifest_path,
            dataset_section=placeholder_section,
            ground_truth_path=ground_truth_path,
            db_path=db_path,
            verification_status="incomplete",
        )
    except Exception:
        # Never mask the primary failure if the manifest path itself is unwritable
        pass


def run_initialization_pipeline(
    *,
    database_url: str | None = None,
    ground_truth_path: Path | None = None,
    manifest_path: Path | None = None,
    backup_dir: Path | None = None,
    snapshot_date: Any = None,
    history_days: int | None = None,
    seed: int | None = None,
    dataset_name: str | None = None,
    dataset_version: str | None = None,
) -> PipelineReport:
    """Run the non-destructive Phase 2 migration, seeding, artifact, and verification pipeline."""
    target_url = database_url or settings.database_url
    gt_path = (ground_truth_path or default_ground_truth_path()).resolve()
    mf_path = (manifest_path or default_manifest_path()).resolve()
    bkp_dir = (backup_dir or settings.backup_dir).resolve()
    snap = snapshot_date or settings.snapshot_date
    days = history_days if history_days is not None else settings.history_days
    sim_seed = seed if seed is not None else settings.simulation_seed
    ds_name = dataset_name or settings.dataset_name
    ds_ver = dataset_version or settings.dataset_version

    # Step 1: Migrate safely if needed (never touches populated DBs or unexpected revisions)
    migration = ensure_database_at_head(target_url, bkp_dir)
    db_path = _resolve_sqlite_file_path(target_url)

    # Step 2: Run deterministic simulation & pre-seed domain assertions
    sim = run_simulation(snapshot_date=snap, history_days=days, seed=sim_seed)
    validate_simulation_result(sim)

    expected_gt_bytes, expected_gt_rows = canonical_ground_truth_bytes(sim)
    expected_gt_sha = hashlib.sha256(expected_gt_bytes).hexdigest()

    # Step 3: Seed operationally in one transaction (or verify matching fingerprint)
    engine = create_db_engine(target_url)
    try:
        SessionFactory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
        with SessionFactory() as session:
            seeding = seed_operational_database(session, sim)
    finally:
        engine.dispose()

    # Step 4: Verify or recover isolated ground-truth CSV and manifest (DB stays untouched)
    recovered_gt = False
    gt_needs_write = seeding.action == "seeded"
    if not gt_needs_write:
        try:
            verify_ground_truth_artifact(
                gt_path,
                expected_sha256=expected_gt_sha,
                expected_rows=expected_gt_rows,
            )
        except Exception:
            gt_needs_write = True
            recovered_gt = True

    if gt_needs_write:
        try:
            _, gt_sha, gt_rows = write_ground_truth_artifact(sim, gt_path)
        except Exception as exc:
            _best_effort_mark_incomplete_manifest(
                mf_path,
                sim=sim,
                dataset_name=ds_name,
                dataset_version=ds_ver,
                schema_revision=migration.current_revision,
                ground_truth_path=gt_path,
                db_path=db_path,
                ground_truth_sha256=None,
                ground_truth_rows=expected_gt_rows,
            )
            raise RuntimeError(
                f"Ground-truth artifact write failed after DB state '{seeding.action}': {exc}. "
                "Committed operational database has been preserved intact; pipeline verification is incomplete. "
                "Retry initialization to recover artifacts."
            ) from exc
    else:
        gt_sha, gt_rows = expected_gt_sha, expected_gt_rows

    expected_dataset = build_deterministic_manifest_dataset_section(
        sim,
        dataset_name=ds_name,
        dataset_version=ds_ver,
        schema_revision=migration.current_revision,
        ground_truth_sha256=gt_sha,
        ground_truth_rows=gt_rows,
    )

    ok_mf, _reason = _is_valid_manifest_on_disk(
        mf_path,
        expected_dataset_section=expected_dataset,
        require_complete=True,
    )
    manifest_needs_write = seeding.action == "seeded" or not ok_mf
    recovered_manifest = manifest_needs_write and seeding.action == "already_seeded"

    if manifest_needs_write:
        try:
            write_dataset_manifest(
                mf_path,
                dataset_section=expected_dataset,
                ground_truth_path=gt_path,
                db_path=db_path,
                verification_status="complete",
            )
        except Exception as exc:
            raise RuntimeError(
                f"Dataset manifest write failed after DB state '{seeding.action}': {exc}. "
                "Committed operational database has been preserved intact; pipeline verification is incomplete. "
                "Retry initialization to recover the manifest."
            ) from exc

    # Step 5: Mandatory cross-resource post-run verification across all 5 dimensions
    verification = verify_initialized_environment(
        database_url=target_url,
        manifest_path=mf_path,
        ground_truth_path=gt_path,
        sim=sim,
        dataset_name=ds_name,
        dataset_version=ds_ver,
    )

    if seeding.action == "seeded":
        status = "initialized"
    elif recovered_gt or recovered_manifest:
        status = "recovered_artifacts"
    else:
        status = "already_initialized"

    return PipelineReport(
        status=status,
        verification_status="complete",
        migration=migration,
        seeding=seeding,
        verification=verification,
        ground_truth_path=gt_path,
        manifest_path=mf_path,
        recovered_ground_truth=recovered_gt,
        recovered_manifest=recovered_manifest,
    )


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Stock Sense Phase 2 database & data pipeline")
    parser.add_argument(
        "command",
        choices=("inspect", "verify", "initialize"),
        help="Read-only 'inspect', full cross-resource 'verify', or 'initialize' pipeline.",
    )
    parser.add_argument(
        "--confirm",
        action="store_true",
        default=False,
        help="Explicit safety confirmation required for the 'initialize' command.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Explicit CLI entrypoint (never invoked automatically on module import)."""
    args = _parse_args(argv)
    if args.command == "inspect":
        info = inspect_database_state(settings.database_url)
        print(json.dumps(
            {
                "db_path": _relative_artifact_label(info.db_path),
                "current_revision": info.current_revision,
                "head_revision": info.head_revision,
                "integrity_ok": info.integrity_ok,
                "table_counts": info.table_counts,
                "metadata_diff_count": info.metadata_diff_count,
            },
            indent=2,
        ))
        return 0
    if args.command == "verify":
        report = verify_initialized_environment(
            database_url=settings.database_url,
            manifest_path=default_manifest_path(),
            ground_truth_path=default_ground_truth_path(),
        )
        print(json.dumps(
            {
                "verified": report.verified,
                "schema_revision": report.schema_revision,
                "operational_tables_fingerprint": report.operational_tables_fingerprint,
                "simulation_fingerprint": report.simulation_fingerprint,
                "ground_truth_sha256": report.ground_truth_sha256,
                "ground_truth_rows": report.ground_truth_rows,
            },
            indent=2,
        ))
        return 0

    if not args.confirm:
        print(
            "Refusing to run 'initialize' without --confirm. "
            "No database connection, migration, or seeding was attempted.",
            file=sys.stderr,
        )
        return 2

    result = run_initialization_pipeline()
    print(json.dumps(
        {
            "status": result.status,
            "verification_status": result.verification_status,
            "migration": result.migration.action,
            "seeding": result.seeding.action,
            "recovered_ground_truth": result.recovered_ground_truth,
            "recovered_manifest": result.recovered_manifest,
            "operational_tables_fingerprint": result.verification.operational_tables_fingerprint,
            "ground_truth_sha256": result.verification.ground_truth_sha256,
        },
        indent=2,
    ))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
