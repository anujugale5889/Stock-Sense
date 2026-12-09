"""Pydantic schemas for expiry intelligence and human batch review."""

from datetime import date, datetime
from typing import Literal

from pydantic import Field

from app.schemas.common import StrictSchema

ExpiryCohort = Literal[
    "expired",
    "expiring_30d",
    "expiring_60d",
    "expiring_90d",
    "healthy",
    "quarantined",
    "missing_expiry",
]


class ExpiryBatchItem(StrictSchema):
    """FEFO-prioritized batch expiry row."""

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
    cohort: ExpiryCohort
    quarantined_at: date | None
    reviewed_at: datetime | None
    fefo_priority_rank: int


class ExpirySummaryBucket(StrictSchema):
    """Aggregated expiry counts/units per facility or medicine."""

    key_id: str
    label: str
    expired_units: int
    expiring_30d_units: int
    expiring_60d_units: int
    quarantined_units: int
    reviewed_batches: int
    unreviewed_at_risk_batches: int


class ExpiryIntelligenceResponse(StrictSchema):
    """Expiry intelligence register with facility & medicine summaries."""

    reference_date: date
    window_days: int | None
    expired_batches_count: int
    expiring_30d_count: int
    expiring_60d_count: int
    expiring_90d_count: int
    quarantined_count: int
    reviewed_count: int
    by_facility: list[ExpirySummaryBucket]
    by_medicine: list[ExpirySummaryBucket]
    total: int
    limit: int
    offset: int
    items: list[ExpiryBatchItem]


class ReviewBatchRequest(StrictSchema):
    """Human confirmation request for marking an expiry batch reviewed."""

    reviewed_by: str = Field(default="Alex Morgan", min_length=2, max_length=80)
    notes: str | None = Field(default=None, max_length=255)


class ReviewBatchResponse(StrictSchema):
    """Confirmation response after recording batch review without changing stock."""

    batch: ExpiryBatchItem
    message: str
