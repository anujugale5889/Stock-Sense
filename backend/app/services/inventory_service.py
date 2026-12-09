"""Operational inventory, FEFO batch register, and atomic receipt ledger service."""

from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.db.models import (
    ActivityLog,
    Facility,
    InventoryBatch,
    InventoryTransaction,
    Medicine,
)
from app.schemas.inventory import (
    BatchItem,
    BatchListResponse,
    InventoryTransactionItem,
    InventoryTransactionListResponse,
    MedicineDetailResponse,
    ReceiveStockRequest,
    ReceiveStockResponse,
)
from app.services.stock_metrics import ApiDomainError, build_medicine_summaries


def _to_batch_item(
    b: InventoryBatch,
    *,
    fac_map: dict[str, Facility],
    med_map: dict[str, Medicine],
    reference_date: date,
) -> BatchItem:
    fac = fac_map[b.facility_id]
    med = med_map[b.medicine_id]
    days_left = (b.expiry_date - reference_date).days if b.expiry_date is not None else None
    return BatchItem(
        id=b.id,
        facility_id=b.facility_id,
        facility_code=fac.code,
        facility_name=fac.name,
        medicine_id=b.medicine_id,
        medicine_name=med.name,
        batch_number=b.batch_number,
        quantity_on_hand=b.quantity_on_hand,
        quantity_reserved=b.quantity_reserved,
        usable_quantity=b.usable_quantity(reference_date),
        expiry_date=b.expiry_date,
        received_date=b.received_date,
        days_until_expiry=days_left,
        status=b.status,
        quarantined_at=b.quarantined_at,
        reviewed_at=b.reviewed_at,
    )


def list_batches(
    db: Session,
    *,
    reference_date: date,
    facility_id: str | None = None,
    medicine_id: str | None = None,
    status: str | None = None,
    include_depleted: bool = False,
    search: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> BatchListResponse:
    """List inventory batches in deterministic FEFO order with optional filters and pagination."""
    fac_map = {f.id: f for f in db.scalars(select(Facility)).all()}
    med_map = {m.id: m for m in db.scalars(select(Medicine)).all()}

    conditions = []
    if facility_id is not None:
        if facility_id not in fac_map:
            raise ApiDomainError(
                status_code=404,
                code="facility_not_found",
                message=f"Unknown facility_id: {facility_id}",
            )
        conditions.append(InventoryBatch.facility_id == facility_id)
    if medicine_id is not None:
        if medicine_id not in med_map:
            raise ApiDomainError(
                status_code=404,
                code="medicine_not_found",
                message=f"Unknown medicine_id: {medicine_id}",
            )
        conditions.append(InventoryBatch.medicine_id == medicine_id)
    if status is not None:
        conditions.append(InventoryBatch.status == status)
    elif not include_depleted:
        conditions.append(InventoryBatch.status != "depleted")

    if search:
        needle = search.strip()
        if needle:
            conditions.append(
                or_(
                    InventoryBatch.batch_number.contains(needle, autoescape=True),
                    Medicine.name.contains(needle, autoescape=True),
                    Facility.name.contains(needle, autoescape=True),
                )
            )

    stmt = (
        select(InventoryBatch)
        .join(Medicine, Medicine.id == InventoryBatch.medicine_id)
        .join(Facility, Facility.id == InventoryBatch.facility_id)
        .where(*conditions)
        .order_by(
            InventoryBatch.expiry_date.asc(),
            InventoryBatch.received_date.asc(),
            InventoryBatch.id.asc(),
        )
    )
    total = db.scalar(
        select(func.count(InventoryBatch.id))
        .select_from(InventoryBatch)
        .join(Medicine, Medicine.id == InventoryBatch.medicine_id)
        .join(Facility, Facility.id == InventoryBatch.facility_id)
        .where(*conditions)
    ) or 0
    sliced = db.scalars(stmt.limit(limit).offset(offset)).all()
    return BatchListResponse(
        reference_date=reference_date,
        total=total,
        limit=limit,
        offset=offset,
        items=[
            _to_batch_item(b, fac_map=fac_map, med_map=med_map, reference_date=reference_date)
            for b in sliced
        ],
    )


def get_medicine_detail(
    db: Session,
    *,
    medicine_id: str,
    reference_date: date,
) -> MedicineDetailResponse:
    """Return network/facility metrics and non-depleted FEFO batches for one medicine."""
    summaries = build_medicine_summaries(db, reference_date=reference_date)
    med = next((m for m in summaries if m.id == medicine_id), None)
    if med is None:
        raise ApiDomainError(
            status_code=404,
            code="medicine_not_found",
            message=f"Medicine {medicine_id!r} was not found.",
        )

    batch_resp = list_batches(
        db,
        reference_date=reference_date,
        medicine_id=medicine_id,
        include_depleted=False,
        limit=500,
        offset=0,
    )
    return MedicineDetailResponse(medicine=med, batches=batch_resp.items)


def list_inventory_transactions(
    db: Session,
    *,
    facility_id: str | None = None,
    medicine_id: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> InventoryTransactionListResponse:
    """List operational receipt and adjustment ledger records newest-first."""
    stmt = select(InventoryTransaction).order_by(
        InventoryTransaction.created_at.desc(),
        InventoryTransaction.id.desc(),
    )
    if facility_id is not None:
        stmt = stmt.where(InventoryTransaction.facility_id == facility_id)
    if medicine_id is not None:
        stmt = stmt.where(InventoryTransaction.medicine_id == medicine_id)

    total = db.scalar(
        select(func.count()).select_from(stmt.order_by(None).subquery())
    ) or 0
    sliced = db.scalars(stmt.limit(limit).offset(offset)).all()
    batch_ids = {tx.batch_id for tx in sliced}
    batches = (
        {
            batch_id: batch_number
            for batch_id, batch_number in db.execute(
                select(InventoryBatch.id, InventoryBatch.batch_number).where(
                    InventoryBatch.id.in_(batch_ids)
                )
            ).all()
        }
        if batch_ids
        else {}
    )
    return InventoryTransactionListResponse(
        total=total,
        limit=limit,
        offset=offset,
        items=[
            InventoryTransactionItem(
                id=tx.id,
                facility_id=tx.facility_id,
                medicine_id=tx.medicine_id,
                batch_id=tx.batch_id,
                batch_number=batches.get(tx.batch_id, f"#{tx.batch_id}"),
                transaction_type=tx.transaction_type,
                quantity=tx.quantity,
                batch_quantity_before=tx.batch_quantity_before,
                batch_quantity_after=tx.batch_quantity_after,
                transaction_date=tx.transaction_date,
                reference_code=tx.reference_code,
                notes=tx.notes,
                recorded_by=tx.recorded_by,
                created_at=tx.created_at,
            )
            for tx in sliced
        ],
    )


def receive_stock(
    db: Session,
    *,
    payload: ReceiveStockRequest,
) -> ReceiveStockResponse:
    """Atomically receive stock into a batch and record InventoryTransaction + ActivityLog.

    Historical DailyConsumption records are never mutated.
    """
    eff_date = payload.received_date or date.today()
    now_ts = datetime.now(timezone.utc)

    fac_map = {f.id: f for f in db.scalars(select(Facility)).all()}
    med_map = {m.id: m for m in db.scalars(select(Medicine)).all()}

    if payload.batch_id is not None:
        batch = db.get(InventoryBatch, payload.batch_id)
        if batch is None:
            raise ApiDomainError(
                status_code=404,
                code="batch_not_found",
                message=f"InventoryBatch id={payload.batch_id} was not found.",
            )
        if batch.status in ("quarantined", "expired"):
            raise ApiDomainError(
                status_code=409,
                code="batch_ineligible_for_receipt",
                message=f"Cannot receive stock into {batch.status} batch {batch.batch_number}.",
            )
        if batch.expiry_date <= eff_date:
            raise ApiDomainError(
                status_code=409,
                code="batch_expired",
                message=f"Cannot receive into batch {batch.batch_number} expiring {batch.expiry_date}.",
            )
        before_qty = batch.quantity_on_hand
        batch.quantity_on_hand += payload.units
        if batch.status == "depleted":
            batch.status = "active"
        batch.updated_at = now_ts
    else:
        if not (payload.facility_id and payload.medicine_id and payload.batch_number and payload.expiry_date):
            raise ApiDomainError(
                status_code=400,
                code="invalid_receipt_payload",
                message="Provide either batch_id or (facility_id, medicine_id, batch_number, expiry_date).",
            )
        if payload.facility_id not in fac_map:
            raise ApiDomainError(
                status_code=404,
                code="facility_not_found",
                message=f"Unknown facility_id: {payload.facility_id}",
            )
        if payload.medicine_id not in med_map:
            raise ApiDomainError(
                status_code=404,
                code="medicine_not_found",
                message=f"Unknown medicine_id: {payload.medicine_id}",
            )
        if payload.expiry_date <= eff_date:
            raise ApiDomainError(
                status_code=400,
                code="invalid_expiry_date",
                message="Received batch expiry_date must be after received_date.",
            )

        existing = db.scalar(
            select(InventoryBatch).where(
                InventoryBatch.facility_id == payload.facility_id,
                InventoryBatch.medicine_id == payload.medicine_id,
                InventoryBatch.batch_number == payload.batch_number,
            )
        )
        if existing is not None:
            if existing.status in ("quarantined", "expired"):
                raise ApiDomainError(
                    status_code=409,
                    code="batch_ineligible_for_receipt",
                    message=f"Refusing receipt into {existing.status} batch {existing.batch_number}.",
                )
            if existing.expiry_date != payload.expiry_date:
                raise ApiDomainError(
                    status_code=409,
                    code="expiry_date_mismatch",
                    message=(
                        f"Existing batch {existing.batch_number} has expiry {existing.expiry_date}, "
                        f"not {payload.expiry_date}."
                    ),
                )
            before_qty = existing.quantity_on_hand
            existing.quantity_on_hand += payload.units
            if existing.status == "depleted":
                existing.status = "active"
            existing.updated_at = now_ts
            batch = existing
        else:
            before_qty = 0
            batch = InventoryBatch(
                facility_id=payload.facility_id,
                medicine_id=payload.medicine_id,
                batch_number=payload.batch_number,
                quantity_on_hand=payload.units,
                quantity_reserved=0,
                expiry_date=payload.expiry_date,
                received_date=eff_date,
                status="active",
                quarantined_at=None,
                reviewed_at=None,
                created_at=now_ts,
                updated_at=now_ts,
            )
            db.add(batch)
            db.flush()

    tx = InventoryTransaction(
        facility_id=batch.facility_id,
        medicine_id=batch.medicine_id,
        batch_id=batch.id,
        transaction_type="receipt",
        quantity=payload.units,
        batch_quantity_before=before_qty,
        batch_quantity_after=batch.quantity_on_hand,
        transaction_date=eff_date,
        reference_code=payload.reference_code,
        notes=payload.notes,
        recorded_by=payload.recorded_by,
        created_at=now_ts,
    )
    db.add(tx)
    med = med_map[batch.medicine_id]
    db.add(
        ActivityLog(
            event_type="stock_received",
            title="Stock received",
            detail=f"{payload.units} units · {med.name} ({batch.batch_number})",
            facility_id=batch.facility_id,
            medicine_id=batch.medicine_id,
            created_at=now_ts,
        )
    )
    db.commit()
    db.refresh(batch)
    db.refresh(tx)

    eval_date = max(eff_date, batch.received_date)
    return ReceiveStockResponse(
        batch=_to_batch_item(batch, fac_map=fac_map, med_map=med_map, reference_date=eval_date),
        transaction=InventoryTransactionItem(
            id=tx.id,
            facility_id=tx.facility_id,
            medicine_id=tx.medicine_id,
            batch_id=tx.batch_id,
            batch_number=batch.batch_number,
            transaction_type=tx.transaction_type,
            quantity=tx.quantity,
            batch_quantity_before=tx.batch_quantity_before,
            batch_quantity_after=tx.batch_quantity_after,
            transaction_date=tx.transaction_date,
            reference_code=tx.reference_code,
            notes=tx.notes,
            recorded_by=tx.recorded_by,
            created_at=tx.created_at,
        ),
    )
