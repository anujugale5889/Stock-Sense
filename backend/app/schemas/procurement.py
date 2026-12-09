"""Pydantic schemas for procurement recommendations, drafts, purchase orders, and redistribution."""

from datetime import date, datetime
from typing import Literal

from pydantic import Field

from app.schemas.common import StrictSchema

ActionType = Literal["purchase", "redistribution"]
DraftStatus = Literal["draft", "submitted", "discarded"]


class ProcurementRecommendationItem(StrictSchema):
    """Explainable operational replenishment suggestion (never auto-submitted)."""

    facility_id: str
    facility_code: str
    facility_name: str
    medicine_id: str
    medicine_name: str
    category: str
    supplier_id: str
    supplier_name: str
    expected_lead_time_days: int
    action_type: ActionType
    source_facility_id: str | None
    usable_stock: int
    incoming_transfer_units: int
    outstanding_po_units: int
    net_position: int
    trailing_daily_use: float
    coverage_days: float
    safety_buffer_days: int
    target_coverage_days: int
    recommended_units: int
    depot_available_units: int
    explanation: str
    existing_draft_id: int | None = None


class ProcurementRecommendationsResponse(StrictSchema):
    """Collection of operationally derived procurement recommendations."""

    reference_date: date
    total: int
    items: list[ProcurementRecommendationItem]


class ProcurementDraftOut(StrictSchema):
    """Operational ProcurementDraftItem record."""

    id: int
    facility_id: str
    facility_name: str
    medicine_id: str
    medicine_name: str
    source_facility_id: str | None
    action_type: ActionType
    recommended_units: int
    draft_units: int
    status: DraftStatus
    updated_at: datetime


class ProcurementDraftListResponse(StrictSchema):
    """Filtered procurement draft list."""

    total: int
    items: list[ProcurementDraftOut]


class CreateDraftRequest(StrictSchema):
    """Explicit draft creation payload (recommended_units computed operationally)."""

    facility_id: str = Field(min_length=1, max_length=32)
    medicine_id: str = Field(min_length=1, max_length=32)
    draft_units: int | None = Field(default=None, ge=1, le=999_999)
    action_type: ActionType | None = None
    source_facility_id: str | None = Field(default=None, max_length=32)


class UpdateDraftRequest(StrictSchema):
    """Explicit draft quantity edit payload."""

    draft_units: int = Field(ge=1, le=999_999)


class SubmitDraftsRequest(StrictSchema):
    """Explicit human authorization required to submit drafts (never auto-orders)."""

    draft_ids: list[int] = Field(min_length=1, max_length=100)
    authorised_by: str = Field(min_length=2, max_length=80)
    confirm_submit: Literal[True]


class SubmitDraftsResponse(StrictSchema):
    """Confirmation payload after marking drafts submitted."""

    submitted_count: int
    authorised_by: str
    items: list[ProcurementDraftOut]


class PurchaseOrderOut(StrictSchema):
    """Operational PO record (internal simulator delivery schedule excluded)."""

    id: int
    order_number: str
    facility_id: str
    medicine_id: str
    medicine_name: str
    supplier_id: str
    supplier_name: str
    received_batch_id: int | None
    ordered_date: date
    expected_delivery_date: date
    actual_delivery_date: date | None
    quantity_ordered: int
    quantity_delivered: int | None
    outstanding_quantity: int
    status: str
    created_at: datetime


class PurchaseOrderListResponse(StrictSchema):
    """Paginated purchase order list."""

    total: int
    limit: int
    offset: int
    items: list[PurchaseOrderOut]


class RedistributionRecommendationItem(StrictSchema):
    """Explainable donor -> recipient transfer suggestion respecting safety & expiry bounds."""

    source_facility_id: str
    source_facility_code: str
    source_facility_name: str
    target_facility_id: str
    target_facility_code: str
    target_facility_name: str
    medicine_id: str
    medicine_name: str
    source_usable_stock: int
    source_reserved_buffer: int
    source_transferable_units: int
    target_usable_stock: int
    target_pending_in: int
    target_trailing_daily_use: float
    target_coverage_days: float
    recommended_units: int
    eligible_fefo_batch_id: int
    eligible_batch_number: str
    eligible_batch_expiry: date
    safety_margin_days: int
    explanation: str


class RedistributionRecommendationsResponse(StrictSchema):
    """Available surplus redistribution opportunities."""

    reference_date: date
    total: int
    items: list[RedistributionRecommendationItem]


class StockTransferOut(StrictSchema):
    """Operational StockTransfer record."""

    id: int
    source_facility_id: str
    target_facility_id: str
    medicine_id: str
    medicine_name: str
    source_batch_id: int | None
    destination_batch_id: int | None
    quantity: int
    status: str
    request_group_id: str | None
    authorised_by: str | None
    requested_at: datetime
    authorised_at: datetime | None
    dispatched_at: datetime | None
    completed_at: datetime | None


class StockTransferListResponse(StrictSchema):
    """Paginated redistribution transfer history."""

    total: int
    limit: int
    offset: int
    items: list[StockTransferOut]


class CreateRecommendedTransferRequest(StrictSchema):
    """Explicit operator request to create a 'recommended' transfer draft (unreserved)."""

    source_facility_id: str = Field(min_length=1, max_length=32)
    target_facility_id: str = Field(min_length=1, max_length=32)
    medicine_id: str = Field(min_length=1, max_length=32)
    quantity: int = Field(ge=1, le=999_999)
    requested_by: str = Field(min_length=2, max_length=80)


class TransferDecisionRequest(StrictSchema):
    """Explicit human authorization/rejection payload for an inter-facility transfer."""

    authorised_by: str = Field(min_length=2, max_length=80)
    confirm: Literal[True]
    notes: str | None = Field(default=None, max_length=255)

