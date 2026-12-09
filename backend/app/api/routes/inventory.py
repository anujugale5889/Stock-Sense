"""Operational inventory, batch register, and additive receipt ledger routes."""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Facility
from app.db.session import get_db
from app.schemas.common import ErrorResponse, RiskTier
from app.schemas.inventory import (
    BatchListResponse,
    InventoryTransactionListResponse,
    MedicineDetailResponse,
    MedicineListResponse,
    ReceiveStockRequest,
    ReceiveStockResponse,
)
from app.services.inventory_service import (
    get_medicine_detail,
    list_batches,
    list_inventory_transactions,
    receive_stock,
)
from app.services.stock_metrics import (
    ApiDomainError,
    build_medicine_summaries,
    resolve_reference_date,
)

router = APIRouter(tags=["inventory"])


@router.get(
    "/inventory",
    response_model=MedicineListResponse,
    responses={400: {"model": ErrorResponse}, 404: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
def get_inventory_summary(
    facility_id: str | None = Query(default=None, min_length=1, max_length=32),
    category: str | None = Query(default=None, min_length=1, max_length=60),
    risk_tier: RiskTier | None = Query(default=None),
    low_stock_only: bool = Query(default=False),
    search: str | None = Query(default=None, min_length=1, max_length=80),
    reference_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
) -> MedicineListResponse:
    """List operational medicine inventory summaries with safe filtering."""
    ref_date = resolve_reference_date(reference_date)
    if facility_id is not None:
        facility = db.scalar(select(Facility).where(Facility.id == facility_id))
        if facility is None:
            raise ApiDomainError(
                status_code=404,
                code="facility_not_found",
                message=f"Facility '{facility_id}' was not found.",
            )

    items = build_medicine_summaries(
        db,
        reference_date=ref_date,
        category=category,
        risk_tier=risk_tier,
    )

    if search is not None and search.strip():
        needle = search.strip().lower()
        items = [
            item
            for item in items
            if needle in item.id.lower()
            or needle in item.name.lower()
            or needle in item.category.lower()
        ]

    if low_stock_only:
        items = [
            item
            for item in items
            if item.risk_tier in {"critical", "high", "medium"} or item.open_stockout_count > 0
        ]

    if facility_id is not None:
        items = [
            item
            for item in items
            if any(pos.facility_id == facility_id for pos in item.facility_positions)
        ]

    return MedicineListResponse(reference_date=ref_date, total=len(items), items=items)


@router.get(
    "/batches",
    response_model=BatchListResponse,
    responses={400: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
def get_batches(
    facility_id: str | None = Query(default=None, min_length=1, max_length=32),
    medicine_id: str | None = Query(default=None, min_length=1, max_length=32),
    status: str | None = Query(default=None, min_length=1, max_length=24),
    include_depleted: bool = Query(default=False),
    search: str | None = Query(default=None, min_length=1, max_length=60),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    reference_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
) -> BatchListResponse:
    """List inventory batches ordered FEFO-first (earliest expiry, null expiry last)."""
    ref_date = resolve_reference_date(reference_date)
    return list_batches(
        db,
        reference_date=ref_date,
        facility_id=facility_id,
        medicine_id=medicine_id,
        status=status,
        include_depleted=include_depleted,
        search=search,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/inventory/transactions",
    response_model=InventoryTransactionListResponse,
    responses={400: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
def get_inventory_transactions(
    facility_id: str | None = Query(default=None, min_length=1, max_length=32),
    medicine_id: str | None = Query(default=None, min_length=1, max_length=32),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> InventoryTransactionListResponse:
    """List operational inventory receipt/adjustment ledger entries without touching DailyConsumption."""
    return list_inventory_transactions(
        db,
        facility_id=facility_id,
        medicine_id=medicine_id,
        limit=limit,
        offset=offset,
    )


# Registered strictly BEFORE /inventory/{medicine_id} so GET /api/inventory/receive yields 405.
@router.post(
    "/inventory/receive",
    response_model=ReceiveStockResponse,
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
def post_receive_stock(
    payload: ReceiveStockRequest,
    db: Session = Depends(get_db),
) -> ReceiveStockResponse:
    """Record a validated stock receipt into InventoryBatch + InventoryTransaction."""
    return receive_stock(db, payload=payload)


@router.api_route(
    "/inventory/receive",
    methods=["GET", "PUT", "PATCH", "DELETE"],
    include_in_schema=False,
)
def reject_receive_wrong_method() -> None:
    """Ensure non-POST requests to /inventory/receive return 405 instead of matching {medicine_id}."""
    raise HTTPException(
        status_code=405,
        detail="Method Not Allowed",
        headers={"Allow": "POST"},
    )


@router.get(
    "/inventory/{medicine_id}",
    response_model=MedicineDetailResponse,
    responses={400: {"model": ErrorResponse}, 404: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
def get_inventory_medicine_detail(
    medicine_id: str,
    reference_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
) -> MedicineDetailResponse:
    """Fetch network/facility breakdown and FEFO batches for a single medicine."""
    ref_date = resolve_reference_date(reference_date)
    return get_medicine_detail(db, medicine_id=medicine_id, reference_date=ref_date)
