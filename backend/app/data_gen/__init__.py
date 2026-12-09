"""Deterministic synthetic healthcare supply-chain data engine for Stock Sense."""

from app.data_gen.catalog import CATALOG_VERSION, TRANSFER_SAFETY_MARGIN_DAYS
from app.data_gen.fingerprint import (
    compute_operational_db_fingerprint,
    compute_simulation_fingerprint,
    compute_simulation_tables_fingerprint,
)
from app.data_gen.simulator import (
    SIMULATOR_VERSION,
    SimulationResult,
    attribute_stockout_cause,
    estimate_operational_unmet_units,
    run_simulation,
)

__all__ = [
    "CATALOG_VERSION",
    "SIMULATOR_VERSION",
    "SimulationResult",
    "TRANSFER_SAFETY_MARGIN_DAYS",
    "attribute_stockout_cause",
    "compute_operational_db_fingerprint",
    "compute_simulation_fingerprint",
    "compute_simulation_tables_fingerprint",
    "estimate_operational_unmet_units",
    "run_simulation",
]
