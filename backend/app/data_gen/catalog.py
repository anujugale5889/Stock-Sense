"""Versioned synthetic healthcare topology, medicine catalog, and scenario schedules."""

from dataclasses import dataclass

CATALOG_VERSION = "1.0.0"
TRANSFER_SAFETY_MARGIN_DAYS = 7


@dataclass(frozen=True)
class SupplierSpec:
    """Supplier configuration for synthetic replenishment."""

    id: str
    code: str
    name: str
    region: str
    expected_lead_time_days: int
    lead_time_std_days: float


@dataclass(frozen=True)
class FacilitySpec:
    """Facility configuration (1 District Depot hub + 4 PHCs)."""

    id: str
    code: str
    name: str
    facility_type: str
    parent_facility_id: str | None
    region: str
    demand_share: float
    transit_days_from_depot: int
    weekday_weights: tuple[float, float, float, float, float, float, float]
    medicine_multipliers: dict[str, float]


@dataclass(frozen=True)
class MedicineSpec:
    """Essential medicine catalog specification."""

    id: str
    name: str
    category: str
    unit: str
    preferred_supplier_id: str
    network_daily_base: float
    shelf_life_days: int
    season_amplitude: float
    season_phase_days: int
    safety_buffer_days: int = 14
    target_coverage_days: int = 28
    expiry_alert_days: int = 60
    dispersion_k: float = 18.0


@dataclass(frozen=True)
class DemandSpikeWindow:
    """Observable demand-surge scenario window."""

    facility_id: str
    medicine_id: str
    start_day_idx: int
    end_day_idx: int
    multiplier: float
    suppress_replenish_from_day: int


@dataclass(frozen=True)
class SupplierDelayWindow:
    """Scheduled upstream supplier PO delay scenario."""

    medicine_id: str
    trigger_day_idx: int
    delay_days: int
    open_at_snapshot: bool = False


@dataclass(frozen=True)
class ExpiryScenario:
    """Scheduled short-dated batch expiry write-off or quarantine event."""

    kind: str  # "expiry_writeoff" | "quarantine"
    facility_id: str
    medicine_id: str
    batch_suffix: str
    trigger_day_idx: int
    quantity: int
    causes_depletion: bool = True


@dataclass(frozen=True)
class DepotShortageWindow:
    """Scheduled upstream depot depletion scenario."""

    medicine_id: str
    halt_po_start_day: int
    halt_po_end_day: int


@dataclass(frozen=True)
class UnderOrderWindow:
    """Documented operator under-ordering scenario backed by submitted draft items."""

    facility_id: str
    medicine_id: str
    trigger_day_idx: int
    order_fraction: float


SUPPLIERS: tuple[SupplierSpec, ...] = (
    SupplierSpec(
        id="sup-reg",
        code="SUP-REG",
        name="Regional Essential Pharma",
        region="North",
        expected_lead_time_days=3,
        lead_time_std_days=0.8,
    ),
    SupplierSpec(
        id="sup-nat",
        code="SUP-NAT",
        name="National Generics Hub",
        region="Central",
        expected_lead_time_days=6,
        lead_time_std_days=1.5,
    ),
    SupplierSpec(
        id="sup-cold",
        code="SUP-COLD",
        name="Cold-Chain Biologics",
        region="Central",
        expected_lead_time_days=8,
        lead_time_std_days=2.0,
    ),
)

FACILITIES: tuple[FacilitySpec, ...] = (
    FacilitySpec(
        id="depot-01",
        code="DEP-01",
        name="North District Depot",
        facility_type="district_depot",
        parent_facility_id=None,
        region="North",
        demand_share=0.0,
        transit_days_from_depot=0,
        weekday_weights=(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
        medicine_multipliers={},
    ),
    FacilitySpec(
        id="phc-01",
        code="PHC-01",
        name="Urban Hub Clinic",
        facility_type="phc",
        parent_facility_id="depot-01",
        region="North",
        demand_share=0.38,
        transit_days_from_depot=1,
        weekday_weights=(1.18, 1.12, 1.10, 1.08, 1.12, 0.88, 0.52),
        medicine_multipliers={"met": 1.15, "ato": 1.15, "ins": 1.20},
    ),
    FacilitySpec(
        id="phc-02",
        code="PHC-02",
        name="Peri-Urban Health Center",
        facility_type="phc",
        parent_facility_id="depot-01",
        region="North",
        demand_share=0.26,
        transit_days_from_depot=1,
        weekday_weights=(1.02, 1.22, 0.96, 1.20, 0.98, 1.14, 0.48),
        medicine_multipliers={"sal": 1.15, "par": 1.05},
    ),
    FacilitySpec(
        id="phc-03",
        code="PHC-03",
        name="Maternal & Pediatric PHC",
        facility_type="phc",
        parent_facility_id="depot-01",
        region="North",
        demand_share=0.22,
        transit_days_from_depot=1,
        weekday_weights=(1.15, 1.10, 1.12, 1.08, 1.05, 0.90, 0.60),
        medicine_multipliers={"amx": 1.30, "par": 1.20, "ins": 0.70},
    ),
    FacilitySpec(
        id="phc-04",
        code="PHC-04",
        name="Remote Valley PHC",
        facility_type="phc",
        parent_facility_id="depot-01",
        region="North",
        demand_share=0.14,
        transit_days_from_depot=2,
        weekday_weights=(1.05, 1.08, 1.18, 1.00, 1.04, 0.95, 0.70),
        medicine_multipliers={"ins": 0.95, "ato": 0.85},
    ),
)

MEDICINES: tuple[MedicineSpec, ...] = (
    MedicineSpec(
        id="amx",
        name="Amoxicillin 500 mg",
        category="Antibiotic",
        unit="capsule",
        preferred_supplier_id="sup-reg",
        network_daily_base=180.0,
        shelf_life_days=360,
        season_amplitude=0.28,
        season_phase_days=0,
        dispersion_k=14.0,
    ),
    MedicineSpec(
        id="met",
        name="Metformin 500 mg",
        category="Antidiabetic",
        unit="tablet",
        preferred_supplier_id="sup-nat",
        network_daily_base=290.0,
        shelf_life_days=420,
        season_amplitude=0.05,
        season_phase_days=30,
        dispersion_k=28.0,
    ),
    MedicineSpec(
        id="sal",
        name="Salbutamol Inhaler",
        category="Respiratory",
        unit="inhaler",
        preferred_supplier_id="sup-nat",
        network_daily_base=42.0,
        shelf_life_days=300,
        season_amplitude=0.32,
        season_phase_days=15,
        dispersion_k=12.0,
    ),
    MedicineSpec(
        id="ato",
        name="Atorvastatin 20 mg",
        category="Cardiovascular",
        unit="tablet",
        preferred_supplier_id="sup-nat",
        network_daily_base=125.0,
        shelf_life_days=450,
        season_amplitude=0.04,
        season_phase_days=60,
        dispersion_k=26.0,
    ),
    MedicineSpec(
        id="par",
        name="Paracetamol 500 mg",
        category="Analgesic",
        unit="tablet",
        preferred_supplier_id="sup-reg",
        network_daily_base=465.0,
        shelf_life_days=365,
        season_amplitude=0.14,
        season_phase_days=20,
        dispersion_k=20.0,
    ),
    MedicineSpec(
        id="ins",
        name="Insulin glargine",
        category="Antidiabetic",
        unit="vial",
        preferred_supplier_id="sup-cold",
        network_daily_base=10.0,
        shelf_life_days=150,
        season_amplitude=0.05,
        season_phase_days=0,
        dispersion_k=10.0,
    ),
)

DEMAND_SPIKE_WINDOWS: tuple[DemandSpikeWindow, ...] = (
    DemandSpikeWindow(
        facility_id="phc-01",
        medicine_id="sal",
        start_day_idx=100,
        end_day_idx=124,
        multiplier=2.30,
        suppress_replenish_from_day=100,
    ),
    DemandSpikeWindow(
        facility_id="phc-03",
        medicine_id="amx",
        start_day_idx=112,
        end_day_idx=134,
        multiplier=2.25,
        suppress_replenish_from_day=112,
    ),
)

SUPPLIER_DELAY_WINDOWS: tuple[SupplierDelayWindow, ...] = (
    SupplierDelayWindow(
        medicine_id="met",
        trigger_day_idx=158,
        delay_days=16,
        open_at_snapshot=False,
    ),
    SupplierDelayWindow(
        medicine_id="amx",
        trigger_day_idx=437,
        delay_days=12,
        open_at_snapshot=True,
    ),
)

EXPIRY_SCENARIOS: tuple[ExpiryScenario, ...] = (
    ExpiryScenario(
        kind="expiry_writeoff",
        facility_id="phc-04",
        medicine_id="ins",
        batch_suffix="SHORT-EXP",
        trigger_day_idx=205,
        quantity=35,
        causes_depletion=True,
    ),
    ExpiryScenario(
        kind="quarantine",
        facility_id="phc-04",
        medicine_id="sal",
        batch_suffix="QUAR-MID",
        trigger_day_idx=375,
        quantity=75,
        causes_depletion=True,
    ),
    ExpiryScenario(
        kind="quarantine",
        facility_id="phc-02",
        medicine_id="par",
        batch_suffix="QUAR-SNAP",
        trigger_day_idx=443,
        quantity=320,
        causes_depletion=False,
    ),
)

DEPOT_SHORTAGE_WINDOWS: tuple[DepotShortageWindow, ...] = (
    DepotShortageWindow(
        medicine_id="par",
        halt_po_start_day=255,
        halt_po_end_day=312,
    ),
)

UNDER_ORDER_WINDOWS: tuple[UnderOrderWindow, ...] = (
    UnderOrderWindow(
        facility_id="phc-02",
        medicine_id="sal",
        trigger_day_idx=338,
        order_fraction=0.12,
    ),
)
