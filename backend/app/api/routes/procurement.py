"""Procurement planner, purchase order visibility, and redistribution workflow routes."""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.schemas.common import ErrorResponse
from app.schemas.procurement import (
    CreateDraftRequest,
    CreateRecommendedTransferRequest,
    DraftStatus,
    ProcurementDraftListResponse,
    ProcurementDraftOut,
    ProcurementRecommendationsResponse,
    PurchaseOrderListResponse,
    RedistributionRecommendationsResponse,
    StockTransferListResponse,
    StockTransferOut,
    SubmitDraftsRequest,
    SubmitDraftsResponse,
    TransferDecisionRequest,
    UpdateDraftRequest,
)
from app.services.procurement_service import (
    create_draft,
    discard_draft,
    get_procurement_recommendations,
    list_drafts,
    list_purchase_orders,
    submit_drafts,
    update_draft,
)
from app.services.redistribution_service import (
    authorise_transfer,
    create_recommended_transfer,
    get_redistribution_recommendations,
    list_transfers,
    reject_transfer,
)
from app.services.stock_metrics import resolve_reference_date

router = APIRouter(tags=["procurement_and_redistribution"])


@router.get(
    "/procurement/recommendations",
    response_model=ProcurementRecommendationsResponse,
    responses={400: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
def get_procurement_recommendations_route(
    reference_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
) -> ProcurementRecommendationsResponse:
    """Compute explainable operational replenishment suggestions (not auto-ordered)."""
    ref_date = resolve_reference_date(reference_date)
    return get_procurement_recommendations(db, reference_date=ref_date)


@router.get(
    "/procurement/drafts",
    response_model=ProcurementDraftListResponse,
    responses={400: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
def get_procurement_drafts(
    status: DraftStatus | None = Query(default=None),
    db: Session = Depends(get_db),
) -> ProcurementDraftListResponse:
    """List procurement draft records."""
    return list_drafts(db, status=status)


@router.post(
    "/procurement/drafts",
    response_model=ProcurementDraftOut,
    status_code=201,
    responses={
        400: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
)
def post_create_procurement_draft(
    payload: CreateDraftRequest,
    reference_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
) -> ProcurementDraftOut:
    """Create a procurement draft line using operationally derived recommended units."""
    ref_date = resolve_reference_date(reference_date)
    return create_draft(db, payload=payload, reference_date=ref_date)


# Registered strictly BEFORE /procurement/drafts/{draft_id} so GET yields 405 cleanly.
@router.post(
    "/procurement/drafts/submit",
    response_model=SubmitDraftsResponse,
    responses={
        400: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
)
def post_submit_procurement_drafts(
    payload: SubmitDraftsRequest,
    db: Session = Depends(get_db),
) -> SubmitDraftsResponse:
    """Explicit human confirmation submitting selected draft procurement lines."""
    return submit_drafts(db, payload=payload)


@router.api_route(
    "/procurement/drafts/submit",
    methods=["GET", "PUT", "PATCH", "DELETE"],
    include_in_schema=False,
)
def reject_submit_wrong_method() -> None:
    """Ensure non-POST requests to /procurement/drafts/submit return 405 instead of matching {draft_id}."""
    raise HTTPException(
        status_code=405,
        detail="Method Not Allowed",
        headers={"Allow": "POST"},
    )


@router.patch(
    "/procurement/drafts/{draft_id}",
    response_model=ProcurementDraftOut,
    responses={
        400: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
)
def patch_procurement_draft(
    draft_id: int,
    payload: UpdateDraftRequest,
    db: Session = Depends(get_db),
) -> ProcurementDraftOut:
    """Edit draft quantity on a pending procurement draft."""
    return update_draft(db, draft_id=draft_id, payload=payload)


@router.delete(
    "/procurement/drafts/{draft_id}",
    response_model=ProcurementDraftOut,
    responses={
        400: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
)
def delete_procurement_draft(
    draft_id: int,
    db: Session = Depends(get_db),
) -> ProcurementDraftOut:
    """Mark an unsubmitted procurement draft discarded without hard-deleting history."""
    return discard_draft(db, draft_id=draft_id)


@router.get(
    "/purchase-orders",
    response_model=PurchaseOrderListResponse,
    responses={400: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
def get_purchase_orders(
    facility_id: str | None = Query(default=None, min_length=1, max_length=32),
    medicine_id: str | None = Query(default=None, min_length=1, max_length=32),
    status: str | None = Query(default=None, min_length=1, max_length=24),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> PurchaseOrderListResponse:
    """List operational purchase orders without internal simulator schedule fields."""
    return list_purchase_orders(
        db,
        facility_id=facility_id,
        medicine_id=medicine_id,
        status=status,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/redistribution/recommendations",
    response_model=RedistributionRecommendationsResponse,
    responses={400: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
def get_redistribution_recommendations_route(
    reference_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
) -> RedistributionRecommendationsResponse:
    """Compute surplus redistribution opportunities respecting donor safety stock and FEFO margins."""
    ref_date = resolve_reference_date(reference_date)
    return get_redistribution_recommendations(db, reference_date=ref_date)


@router.get(
    "/transfers",
    response_model=StockTransferListResponse,
    responses={400: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
def get_transfers(
    status: str | None = Query(default=None, min_length=1, max_length=24),
    source_facility_id: str | None = Query(default=None, min_length=1, max_length=32),
    target_facility_id: str | None = Query(default=None, min_length=1, max_length=32),
    medicine_id: str | None = Query(default=None, min_length=1, max_length=32),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> StockTransferListResponse:
    """List inter-facility transfer requests and completed movements."""
    return list_transfers(
        db,
        status=status,
        source_facility_id=source_facility_id,
        target_facility_id=target_facility_id,
        medicine_id=medicine_id,
        limit=limit,
        offset=offset,
    )


# Registered strictly BEFORE /transfers/{transfer_id}/... so GET yields 405 cleanly.
@router.post(
    "/transfers/recommend",
    response_model=StockTransferOut,
    status_code=201,
    responses={
        400: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
)
def post_create_recommended_transfer(
    payload: CreateRecommendedTransferRequest,
    reference_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
) -> StockTransferOut:
    """Create a 'recommended' transfer draft awaiting explicit human authorisation."""
    ref_date = resolve_reference_date(reference_date)
    return create_recommended_transfer(db, payload=payload, reference_date=ref_date)


@router.api_route(
    "/transfers/recommend",
    methods=["GET", "PUT", "PATCH", "DELETE"],
    include_in_schema=False,
)
def reject_transfer_recommend_wrong_method() -> None:
    """Ensure non-POST requests to /transfers/recommend return 405 deterministically."""
    raise HTTPException(
        status_code=405,
        detail="Method Not Allowed",
        headers={"Allow": "POST"},
    )


@router.post(
    "/transfers/{transfer_id}/authorise",
    response_model=StockTransferOut,
    responses={
        400: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
)
def post_authorise_transfer(
    transfer_id: int,
    payload: TransferDecisionRequest,
    reference_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
) -> StockTransferOut:
    """Authorise a recommended transfer and reserve donor FEFO batch units atomically."""
    ref_date = resolve_reference_date(reference_date)
    return authorise_transfer(
        db,
        transfer_id=transfer_id,
        payload=payload,
        reference_date=ref_date,
    )


@router.post(
    "/transfers/{transfer_id}/reject",
    response_model=StockTransferOut,
    responses={
        400: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
)
def post_reject_transfer(
    transfer_id: int,
    payload: TransferDecisionRequest,
    db: Session = Depends(get_db),
) -> StockTransferOut:
    """Reject a pending recommended transfer without moving stock."""
    return reject_transfer(db, transfer_id=transfer_id, payload=payload)
