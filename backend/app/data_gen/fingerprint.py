"""Deterministic canonical serialization and primary-key-aware DB fingerprinting."""

from collections.abc import Iterable, Mapping
from datetime import date, datetime, timezone
import hashlib
import json
from typing import TYPE_CHECKING, Any

from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select
from sqlalchemy.orm import Session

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
)

if TYPE_CHECKING:
    from app.data_gen.simulator import SimulationResult

IMMUTABLE_BASELINE_MODELS = (
    Facility,
    Supplier,
    Medicine,
    DailyConsumption,
    StockoutEvent,
    PurchaseOrder,
)

IMMUTABLE_TABLE_NAMES = frozenset(m.__tablename__ for m in IMMUTABLE_BASELINE_MODELS)

OPERATIONAL_TABLE_MODELS = (
    Facility,
    Supplier,
    Medicine,
    InventoryBatch,
    DailyConsumption,
    StockoutEvent,
    PurchaseOrder,
    StockTransfer,
    ProcurementDraftItem,
    ActivityLog,
)


def normalize_canonical_value(value: Any) -> Any:
    """Normalize Python/SQLite types consistently for deterministic hashing.

    - Booleans are checked before integers because bool is a subclass of int.
    - Dates serialize as ISO-8601 YYYY-MM-DD.
    - Datetimes normalize naive values as UTC and format as UTC ISO-8601 seconds.
    - Floats round to 6 decimal places.
    - None remains None (JSON null).
    """
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return round(value, 6)
    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _model_schema_metadata(model_cls: type[Any]) -> tuple[str, list[str], list[str]]:
    """Return (table_name, pk_col_names, all_col_names) from SQLAlchemy mapper."""
    mapper = sa_inspect(model_cls)
    table_name = model_cls.__tablename__
    pk_cols = [col.key for col in mapper.primary_key]
    all_cols = [col.key for col in mapper.columns]
    return table_name, pk_cols, all_cols


def _canonical_json_sha256(payload: Any) -> str:
    """Serialize payload as compact, key-sorted UTF-8 JSON and return SHA-256 hex digest."""
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _serialize_records(
    records: Iterable[Mapping[str, Any] | Any],
    pk_cols: list[str],
    all_cols: list[str],
) -> list[dict[str, Any]]:
    """Extract normalized columns from ORM instances or dicts and sort by actual PK tuple."""
    serialized: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    for rec in records:
        if isinstance(rec, Mapping):
            row_dict = {col: normalize_canonical_value(rec[col]) for col in all_cols}
        else:
            row_dict = {col: normalize_canonical_value(getattr(rec, col)) for col in all_cols}
        pk_key = tuple(row_dict[pk] for pk in pk_cols)
        serialized.append((pk_key, row_dict))
    serialized.sort(key=lambda item: item[0])
    return [item[1] for item in serialized]


def compute_models_db_fingerprint(session: Session, models: Iterable[type[Any]]) -> str:
    """Compute canonical SHA-256 fingerprint across a specified ordered collection of ORM tables."""
    table_payload: dict[str, list[dict[str, Any]]] = {}
    for model_cls in models:
        table_name, pk_cols, all_cols = _model_schema_metadata(model_cls)
        order_clauses = [getattr(model_cls, pk) for pk in pk_cols]
        rows = session.scalars(select(model_cls).order_by(*order_clauses)).all()
        table_payload[table_name] = _serialize_records(rows, pk_cols, all_cols)
    return _canonical_json_sha256(table_payload)


def compute_models_sim_fingerprint(
    sim_result: "SimulationResult",
    models: Iterable[type[Any]],
) -> str:
    """Compute canonical SHA-256 fingerprint across specified ORM models from a SimulationResult."""
    records_by_table = sim_result.records_by_table()
    table_payload: dict[str, list[dict[str, Any]]] = {}
    for model_cls in models:
        table_name, pk_cols, all_cols = _model_schema_metadata(model_cls)
        table_payload[table_name] = _serialize_records(
            records_by_table[table_name],
            pk_cols,
            all_cols,
        )
    return _canonical_json_sha256(table_payload)


def compute_operational_db_fingerprint(session: Session) -> str:
    """Compute canonical SHA-256 fingerprint across all 10 seeded operational SQLite tables."""
    return compute_models_db_fingerprint(session, OPERATIONAL_TABLE_MODELS)


def compute_simulation_tables_fingerprint(sim_result: "SimulationResult") -> str:
    """Compute the 10-table canonical SHA-256 fingerprint from an in-memory SimulationResult."""
    return compute_models_sim_fingerprint(sim_result, OPERATIONAL_TABLE_MODELS)


def compute_immutable_db_fingerprint(session: Session) -> str:
    """Compute canonical SHA-256 fingerprint across immutable reference & historical baseline tables."""
    return compute_models_db_fingerprint(session, IMMUTABLE_BASELINE_MODELS)


def compute_simulation_immutable_fingerprint(sim_result: "SimulationResult") -> str:
    """Compute immutable reference & historical baseline fingerprint from a SimulationResult."""
    return compute_models_sim_fingerprint(sim_result, IMMUTABLE_BASELINE_MODELS)


def compute_simulation_fingerprint(sim_result: "SimulationResult") -> str:
    """Compute full simulation fingerprint including simulator and catalog versions."""
    tables_hash = compute_simulation_tables_fingerprint(sim_result)
    envelope = {
        "catalog_version": sim_result.catalog_version,
        "simulator_version": sim_result.simulator_version,
        "snapshot_date": normalize_canonical_value(sim_result.snapshot_date),
        "history_days": sim_result.history_days,
        "random_seed": sim_result.seed,
        "operational_tables_fingerprint": tables_hash,
    }
    return _canonical_json_sha256(envelope)
