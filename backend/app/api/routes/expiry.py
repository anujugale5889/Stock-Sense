"""Batch expiry intelligence and human-reviewed audit routes."""

from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.schemas.common import ErrorResponse
from app.schemas.expiry import (
    ExpiryIntelligenceResponse,
    ReviewBatchRequest,
    ReviewBatchResponse,
)
from app.services.expiry_service import get_expiry_intelligence, review_expiry_batch
from app.services.stock_metrics import resolve_reference_date

router = APIRouter(tags=["expiry"])


@router.get(
    "/expiry",
    response_model=ExpiryIntelligenceResponse,
    responses={400: {"model": ErrorResponse}, 404: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
def get_expiry(
    window_days: int | None = Query(default=90, ge=1, le=3650),
    facility_id: str | None = Query(default=None, min_length=1, max_length=32),
    medicine_id: str | None = Query(default=None, min_length=1, max_length=32),
    include_quarantined: bool = Query(default=True),
    include_expired: bool = Query(default=True),
    reviewed: bool | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=300),
    offset: int = Query(default=0, ge=0),
    reference_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
) -> ExpiryIntelligenceResponse:
    """List FEFO-prioritized expiring/expired/quarantined batches and summaries."""
    ref_date = resolve_reference_date(reference_date)
    return get_expiry_intelligence(
        db,
        reference_date=ref_date,
        window_days=window_days,
        facility_id=facility_id,
        medicine_id=medicine_id,
        include_quarantined=include_quarantined,
        include_expired=include_expired,
        reviewed=reviewed,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/expiry/batches/{batch_id}/review",
    response_model=ReviewBatchResponse,
    responses={
        400: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
)
def post_review_expiry_batch(
    batch_id: int,
    payload: ReviewBatchRequest,
    reference_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
) -> ReviewBatchResponse:
    """Mark an operational batch as reviewed without modifying stock quantities or statuses."""
    ref_date = resolve_reference_date(reference_date)
    return review_expiry_batch(
        db,
        batch_id=batch_id,
        payload=payload,
        reference_date=ref_date,
    )
