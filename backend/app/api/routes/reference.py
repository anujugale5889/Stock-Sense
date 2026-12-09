"""Read-only reference endpoints for facilities, medicines, and suppliers."""

from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.schemas.common import ErrorResponse, RiskTier
from app.schemas.inventory import (
    FacilityListResponse,
    FacilityType,
    MedicineListResponse,
    SupplierListResponse,
)
from app.services.stock_metrics import (
    build_medicine_summaries,
    list_facilities,
    list_suppliers,
    resolve_reference_date,
)

router = APIRouter(tags=["reference"])


@router.get(
    "/facilities",
    response_model=FacilityListResponse,
    responses={400: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
def get_facilities(
    facility_type: FacilityType | None = Query(default=None),
    include_inactive: bool = Query(default=False),
    reference_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
) -> FacilityListResponse:
    """List facilities with point-in-time usable, physical, and reserved stock totals."""
    ref_date = resolve_reference_date(reference_date)
    items = list_facilities(
        db,
        reference_date=ref_date,
        facility_type=facility_type,
        include_inactive=include_inactive,
    )
    return FacilityListResponse(reference_date=ref_date, total=len(items), items=items)


@router.get(
    "/medicines",
    response_model=MedicineListResponse,
    responses={400: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
def get_medicines(
    category: str | None = Query(default=None, min_length=1, max_length=60),
    risk_tier: RiskTier | None = Query(default=None),
    reference_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
) -> MedicineListResponse:
    """List catalog medicines with network and facility-level operational stock metrics."""
    ref_date = resolve_reference_date(reference_date)
    items = build_medicine_summaries(
        db,
        reference_date=ref_date,
        category=category,
        risk_tier=risk_tier,
    )
    return MedicineListResponse(reference_date=ref_date, total=len(items), items=items)


@router.get(
    "/suppliers",
    response_model=SupplierListResponse,
    responses={400: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
def get_suppliers(
    include_inactive: bool = Query(default=False),
    db: Session = Depends(get_db),
) -> SupplierListResponse:
    """List upstream medicine suppliers with expected lead times and catalog counts."""
    items = list_suppliers(db, include_inactive=include_inactive)
    return SupplierListResponse(total=len(items), items=items)
