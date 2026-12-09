"""Pydantic schemas for reference endpoints (facilities, medicines, suppliers)."""

from datetime import date, datetime
from typing import Literal

from pydantic import Field

from app.schemas.common import RiskTier, StrictSchema

FacilityType = Literal["district_depot", "phc"]


class SupplierSummary(StrictSchema):
    """Operational supplier catalog record with linked medicine count."""

    id: str
    code: str
    name: str
    region: str
    expected_lead_time_days: int
    lead_time_std_days: float
    is_active: bool
    medicine_count: int
    created_at: datetime


class FacilityStockSummary(StrictSchema):
    """Facility master record paired with point-in-time operational stock totals."""

    id: str
    code: str
    name: str
    facility_type: FacilityType
    parent_facility_id: str | None
    region: str
    is_active: bool
    physical_stock: int
    usable_stock: int
    reserved_stock: int
    quarantined_stock: int
    active_batch_count: int
    open_stockout_count: int
    created_at: datetime


class FacilityMedicinePosition(StrictSchema):
    """Per-facility usable/physical stock and demand baseline for a single medicine."""

    facility_id: str
    facility_code: str
    facility_name: str
    facility_type: FacilityType
    physical_stock: int
    usable_stock: int
    reserved_stock: int
    quarantined_stock: int
    trailing_daily_use: float | None
    uncensored_days: int
    coverage_days: float | None
    has_open_stockout: bool


class MedicineNetworkSummary(StrictSchema):
    """Network-wide operational summary and facility breakdown for a catalog medicine."""

    id: str
    name: str
    category: str
    unit: str
    preferred_supplier_id: str
    preferred_supplier_name: str
    safety_buffer_days: int
    target_coverage_days: int
    expiry_alert_days: int
    is_essential: bool
    reference_date: date
    physical_stock: int
    usable_stock: int
    reserved_stock: int
    quarantined_stock: int
    active_batch_count: int
    quarantined_batch_count: int
    earliest_expiry_batch: str | None
    earliest_expiry_date: date | None
    trailing_daily_use: float | None
    coverage_days: float | None
    target_stock_units: int | None
    risk_tier: RiskTier | None
    open_stockout_count: int
    facility_positions: list[FacilityMedicinePosition]


class FacilityListResponse(StrictSchema):
    """Deterministic collection response for GET /api/facilities."""

    reference_date: date
    total: int
    items: list[FacilityStockSummary]


class MedicineListResponse(StrictSchema):
    """Deterministic collection response for GET /api/medicines."""

    reference_date: date
    total: int
    items: list[MedicineNetworkSummary]


class SupplierListResponse(StrictSchema):
    """Deterministic collection response for GET /api/suppliers."""

    total: int
    items: list[SupplierSummary]


class BatchItem(StrictSchema):
    """Operational batch register row with FEFO usability metadata."""

    id: int
    facility_id: str
    facility_code: str
    facility_name: str
    medicine_id: str
    medicine_name: str
    batch_number: str
    quantity_on_hand: int
    quantity_reserved: int
    usable_quantity: int
    expiry_date: date | None
    received_date: date
    days_until_expiry: int | None
    status: str
    quarantined_at: date | None
    reviewed_at: datetime | None


class BatchListResponse(StrictSchema):
    """Paginated batch register response."""

    reference_date: date
    total: int
    limit: int
    offset: int
    items: list[BatchItem]


class MedicineDetailResponse(StrictSchema):
    """Detailed single-medicine view with facility breakdown and FEFO batches."""

    medicine: MedicineNetworkSummary
    batches: list[BatchItem]


class ReceiveStockRequest(StrictSchema):
    """Validated payload for recording an operational stock receipt into the ledger."""

    batch_id: int | None = Field(default=None, ge=1)
    facility_id: str | None = Field(default=None, min_length=1, max_length=32)
    medicine_id: str | None = Field(default=None, min_length=1, max_length=32)
    batch_number: str | None = Field(default=None, min_length=1, max_length=40)
    expiry_date: date | None = None
    units: int = Field(ge=1, le=999_999)
    received_date: date | None = None
    reference_code: str | None = Field(default=None, max_length=64)
    notes: str | None = Field(default=None, max_length=255)
    recorded_by: str = Field(default="Alex Morgan", min_length=2, max_length=80)


class InventoryTransactionItem(StrictSchema):
    """Serialized operational inventory receipt/adjustment ledger row."""

    id: int
    facility_id: str
    medicine_id: str
    batch_id: int
    batch_number: str
    transaction_type: str
    quantity: int
    batch_quantity_before: int
    batch_quantity_after: int
    transaction_date: date
    reference_code: str | None
    notes: str | None
    recorded_by: str
    created_at: datetime


class InventoryTransactionListResponse(StrictSchema):
    """Paginated ledger response for inventory transactions."""

    total: int
    limit: int
    offset: int
    items: list[InventoryTransactionItem]


class ReceiveStockResponse(StrictSchema):
    """Response confirming atomic batch update and ledger transaction entry."""

    batch: BatchItem
    transaction: InventoryTransactionItem

