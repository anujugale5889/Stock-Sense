"""Operational replenishment recommendations, draft management, and PO visibility."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import math

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    ActivityLog,
    Facility,
    InventoryBatch,
    Medicine,
    ProcurementDraftItem,
    PurchaseOrder,
    StockTransfer,
    Supplier,
    calculate_usable_stock,
)
from app.schemas.procurement import (
    CreateDraftRequest,
    ProcurementDraftListResponse,
    ProcurementDraftOut,
    ProcurementRecommendationItem,
    ProcurementRecommendationsResponse,
    PurchaseOrderListResponse,
    PurchaseOrderOut,
    SubmitDraftsRequest,
    SubmitDraftsResponse,
    UpdateDraftRequest,
)
from app.services.stock_metrics import ApiDomainError, compute_trailing_uncensored_rates

DEFAULT_TRANSIT_DAYS = {"phc-01": 1, "phc-02": 1, "phc-03": 1, "phc-04": 2}
TRANSFER_EXPIRY_SAFETY_MARGIN_DAYS = 7
DEPOT_ID = "depot-01"


def _outstanding_po_units(po: PurchaseOrder) -> int:
    if po.status in ("ordered", "in_transit", "delayed"):
        return max(0, po.quantity_ordered - (po.quantity_delivered or 0))
    return 0


def _to_draft_out(
    d: ProcurementDraftItem,
    *,
    fac_map: dict[str, Facility],
    med_map: dict[str, Medicine],
) -> ProcurementDraftOut:
    return ProcurementDraftOut(
        id=d.id,
        facility_id=d.facility_id,
        facility_name=fac_map[d.facility_id].name,
        medicine_id=d.medicine_id,
        medicine_name=med_map[d.medicine_id].name,
        source_facility_id=d.source_facility_id,
        action_type=d.action_type,  # type: ignore[arg-type]
        recommended_units=d.recommended_units,
        draft_units=d.draft_units,
        status=d.status,  # type: ignore[arg-type]
        updated_at=d.updated_at,
    )


def get_procurement_recommendations(
    db: Session,
    *,
    reference_date: date,
) -> ProcurementRecommendationsResponse:
    """Compute explainable operational replenishment recommendations without auto-ordering."""
    fac_map = {f.id: f for f in db.scalars(select(Facility).order_by(Facility.id)).all()}
    med_map = {m.id: m for m in db.scalars(select(Medicine).order_by(Medicine.id)).all()}
    sup_map = {s.id: s for s in db.scalars(select(Supplier)).all()}

    batches = db.scalars(select(InventoryBatch)).all()
    batches_by_key: dict[tuple[str, str], list[InventoryBatch]] = {}
    depot_batches_by_med: dict[str, list[InventoryBatch]] = {}
    for b in batches:
        batches_by_key.setdefault((b.facility_id, b.medicine_id), []).append(b)
        if b.facility_id == DEPOT_ID and b.is_usable_on(reference_date):
            depot_batches_by_med.setdefault(b.medicine_id, []).append(b)

    incoming_transfers: dict[tuple[str, str], int] = {}
    for tr in db.scalars(
        select(StockTransfer).where(StockTransfer.status.in_(("authorised", "in_transit")))
    ).all():
        k = (tr.target_facility_id, tr.medicine_id)
        incoming_transfers[k] = incoming_transfers.get(k, 0) + tr.quantity

    outstanding_pos: dict[tuple[str, str], int] = {}
    for po in db.scalars(select(PurchaseOrder)).all():
        out_qty = _outstanding_po_units(po)
        if out_qty > 0:
            k = (po.facility_id, po.medicine_id)
            outstanding_pos[k] = outstanding_pos.get(k, 0) + out_qty

    open_draft_by_key = {
        (d.facility_id, d.medicine_id): d.id
        for d in db.scalars(
            select(ProcurementDraftItem).where(ProcurementDraftItem.status == "draft")
        ).all()
    }

    rates = compute_trailing_uncensored_rates(db, reference_date=reference_date)
    raw_items: list[ProcurementRecommendationItem] = []

    for fac in fac_map.values():
        if fac.facility_type != "phc" or not fac.is_active:
            continue
        transit_days = DEFAULT_TRANSIT_DAYS.get(fac.id, 1)
        for med in med_map.values():
            key = (fac.id, med.id)
            rate_raw, _obs = rates.get(key, (None, 0))
            if rate_raw is None or rate_raw <= 0:
                continue

            usable = calculate_usable_stock(
                batches_by_key.get(key, ()),
                facility_id=fac.id,
                medicine_id=med.id,
                reference_date=reference_date,
            )
            in_tr = incoming_transfers.get(key, 0)
            in_po = outstanding_pos.get(key, 0)
            net_pos = usable + in_tr + in_po
            cov = net_pos / rate_raw
            if cov >= med.safety_buffer_days:
                continue

            sup = sup_map[med.preferred_supplier_id]
            min_expiry = reference_date + timedelta(
                days=transit_days + TRANSFER_EXPIRY_SAFETY_MARGIN_DAYS
            )
            depot_avail = sum(
                max(0, b.quantity_on_hand - b.quantity_reserved)
                for b in depot_batches_by_med.get(med.id, ())
                if b.expiry_date > min_expiry
            )
            q_red = max(0, math.ceil(rate_raw * (med.target_coverage_days + transit_days)) - net_pos)
            q_po = max(
                0,
                math.ceil(
                    rate_raw
                    * (med.target_coverage_days + sup.expected_lead_time_days + transit_days)
                )
                - net_pos,
            )
            if q_red > 0 and depot_avail >= q_red:
                action_type = "redistribution"
                source_fac = DEPOT_ID
                rec_units = min(999_999, q_red)
                reason = (
                    f"Net position ({net_pos} units; {cov:.1f}d coverage) is below {med.safety_buffer_days}d buffer; "
                    f"depot has {depot_avail} eligible units to replenish to {med.target_coverage_days}d target."
                )
            elif q_po > 0:
                action_type = "purchase"
                source_fac = None
                rec_units = min(999_999, q_po)
                reason = (
                    f"Net position ({net_pos} units; {cov:.1f}d coverage) is below {med.safety_buffer_days}d buffer "
                    f"and depot eligible stock ({depot_avail}) cannot cover {q_red} units; supplier PO via {sup.name} "
                    f"accounts for {sup.expected_lead_time_days}d lead time."
                )
            else:
                continue

            raw_items.append(
                ProcurementRecommendationItem(
                    facility_id=fac.id,
                    facility_code=fac.code,
                    facility_name=fac.name,
                    medicine_id=med.id,
                    medicine_name=med.name,
                    category=med.category,
                    supplier_id=sup.id,
                    supplier_name=sup.name,
                    expected_lead_time_days=sup.expected_lead_time_days,
                    action_type=action_type,  # type: ignore[arg-type]
                    source_facility_id=source_fac,
                    usable_stock=usable,
                    incoming_transfer_units=in_tr,
                    outstanding_po_units=in_po,
                    net_position=net_pos,
                    trailing_daily_use=round(rate_raw, 2),
                    coverage_days=round(cov, 1),
                    safety_buffer_days=med.safety_buffer_days,
                    target_coverage_days=med.target_coverage_days,
                    recommended_units=rec_units,
                    depot_available_units=depot_avail,
                    explanation=reason,
                    existing_draft_id=open_draft_by_key.get(key),
                )
            )

    raw_items.sort(key=lambda r: (r.coverage_days, r.facility_id, r.medicine_id))
    return ProcurementRecommendationsResponse(
        reference_date=reference_date,
        total=len(raw_items),
        items=raw_items,
    )


def list_drafts(db: Session, *, status: str | None = None) -> ProcurementDraftListResponse:
    """List procurement drafts ordered newest-first."""
    fac_map = {f.id: f for f in db.scalars(select(Facility)).all()}
    med_map = {m.id: m for m in db.scalars(select(Medicine)).all()}
    stmt = select(ProcurementDraftItem).order_by(
        ProcurementDraftItem.status.asc(),
        ProcurementDraftItem.updated_at.desc(),
        ProcurementDraftItem.id.desc(),
    )
    if status is not None:
        stmt = stmt.where(ProcurementDraftItem.status == status)
    rows = db.scalars(stmt).all()
    items = [_to_draft_out(d, fac_map=fac_map, med_map=med_map) for d in rows]
    return ProcurementDraftListResponse(total=len(items), items=items)


def create_draft(
    db: Session,
    *,
    payload: CreateDraftRequest,
    reference_date: date,
) -> ProcurementDraftOut:
    """Create a procurement draft with operational recommended_units (never auto-submitted)."""
    fac_map = {f.id: f for f in db.scalars(select(Facility)).all()}
    med_map = {m.id: m for m in db.scalars(select(Medicine)).all()}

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
    if payload.source_facility_id is not None and payload.source_facility_id not in fac_map:
        raise ApiDomainError(
            status_code=404,
            code="source_facility_not_found",
            message=f"Unknown source_facility_id: {payload.source_facility_id}",
        )

    existing_open = db.scalar(
        select(ProcurementDraftItem).where(
            ProcurementDraftItem.facility_id == payload.facility_id,
            ProcurementDraftItem.medicine_id == payload.medicine_id,
            ProcurementDraftItem.status == "draft",
        )
    )
    if existing_open is not None:
        raise ApiDomainError(
            status_code=409,
            code="duplicate_open_draft",
            message=f"An active draft (id={existing_open.id}) already exists for {(payload.facility_id, payload.medicine_id)}.",
        )

    recs = get_procurement_recommendations(db, reference_date=reference_date)
    match = next(
        (
            r
            for r in recs.items
            if r.facility_id == payload.facility_id and r.medicine_id == payload.medicine_id
        ),
        None,
    )
    sup_map = {s.id: s for s in db.scalars(select(Supplier)).all()}
    med = med_map[payload.medicine_id]
    sup = sup_map[med.preferred_supplier_id]

    if match is not None:
        rec_units = match.recommended_units
        action_type = payload.action_type or match.action_type
        src_fac = payload.source_facility_id if payload.action_type else match.source_facility_id
    else:
        rates = compute_trailing_uncensored_rates(db, reference_date=reference_date)
        rate_raw, _ = rates.get((payload.facility_id, payload.medicine_id), (None, 0))
        if rate_raw is not None and rate_raw > 0:
            transit_days = DEFAULT_TRANSIT_DAYS.get(payload.facility_id, 1)
            rec_units = min(
                999_999,
                max(1, math.ceil(rate_raw * (med.target_coverage_days + sup.expected_lead_time_days + transit_days))),
            )
        else:
            rec_units = payload.draft_units or 1
        action_type = payload.action_type or "purchase"
        src_fac = payload.source_facility_id

    draft_units = payload.draft_units if payload.draft_units is not None else max(1, rec_units)
    now_ts = datetime.now(timezone.utc)
    item = ProcurementDraftItem(
        facility_id=payload.facility_id,
        medicine_id=payload.medicine_id,
        source_facility_id=src_fac if action_type == "redistribution" else None,
        action_type=action_type,
        recommended_units=rec_units,
        draft_units=draft_units,
        status="draft",
        updated_at=now_ts,
    )
    db.add(item)
    db.add(
        ActivityLog(
            event_type="draft_created",
            title="Procurement draft added",
            detail=f"{draft_units} units · {med.name} ({fac_map[payload.facility_id].code})",
            facility_id=payload.facility_id,
            medicine_id=payload.medicine_id,
            created_at=now_ts,
        )
    )
    db.commit()
    db.refresh(item)
    return _to_draft_out(item, fac_map=fac_map, med_map=med_map)


def update_draft(
    db: Session,
    *,
    draft_id: int,
    payload: UpdateDraftRequest,
) -> ProcurementDraftOut:
    """Update draft_units on an open 'draft' item."""
    item = db.get(ProcurementDraftItem, draft_id)
    if item is None:
        raise ApiDomainError(
            status_code=404,
            code="draft_not_found",
            message=f"ProcurementDraftItem id={draft_id} was not found.",
        )
    if item.status != "draft":
        raise ApiDomainError(
            status_code=409,
            code="draft_not_editable",
            message=f"Cannot modify draft id={draft_id} in status={item.status!r}.",
        )
    item.draft_units = payload.draft_units
    item.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(item)

    fac_map = {f.id: f for f in db.scalars(select(Facility)).all()}
    med_map = {m.id: m for m in db.scalars(select(Medicine)).all()}
    return _to_draft_out(item, fac_map=fac_map, med_map=med_map)


def discard_draft(db: Session, *, draft_id: int) -> ProcurementDraftOut:
    """Mark an open 'draft' item discarded cleanly without deleting historical rows."""
    item = db.get(ProcurementDraftItem, draft_id)
    if item is None:
        raise ApiDomainError(
            status_code=404,
            code="draft_not_found",
            message=f"ProcurementDraftItem id={draft_id} was not found.",
        )
    if item.status != "draft":
        raise ApiDomainError(
            status_code=409,
            code="draft_cannot_discard",
            message=f"Only open 'draft' items can be discarded (current status={item.status!r}).",
        )
    now_ts = datetime.now(timezone.utc)
    item.status = "discarded"
    item.updated_at = now_ts

    fac_map = {f.id: f for f in db.scalars(select(Facility)).all()}
    med_map = {m.id: m for m in db.scalars(select(Medicine)).all()}
    db.add(
        ActivityLog(
            event_type="draft_discarded",
            title="Procurement draft discarded",
            detail=f"Draft #{draft_id} · {med_map[item.medicine_id].name}",
            facility_id=item.facility_id,
            medicine_id=item.medicine_id,
            created_at=now_ts,
        )
    )
    db.commit()
    db.refresh(item)
    return _to_draft_out(item, fac_map=fac_map, med_map=med_map)


def submit_drafts(db: Session, *, payload: SubmitDraftsRequest) -> SubmitDraftsResponse:
    """Require explicit human authorization to mark selected drafts 'submitted' (never auto-orders)."""
    now_ts = datetime.now(timezone.utc)
    fac_map = {f.id: f for f in db.scalars(select(Facility)).all()}
    med_map = {m.id: m for m in db.scalars(select(Medicine)).all()}

    items: list[ProcurementDraftItem] = []
    for did in payload.draft_ids:
        item = db.get(ProcurementDraftItem, did)
        if item is None:
            raise ApiDomainError(
                status_code=404,
                code="draft_not_found",
                message=f"ProcurementDraftItem id={did} was not found.",
            )
        if item.status != "draft":
            raise ApiDomainError(
                status_code=409,
                code="draft_not_submittable",
                message=f"Draft id={did} is already {item.status!r}.",
            )
        items.append(item)

    for item in items:
        item.status = "submitted"
        item.updated_at = now_ts
        db.add(
            ActivityLog(
                event_type="draft_submitted",
                title="Procurement draft submitted",
                detail=(
                    f"{item.draft_units} units · {med_map[item.medicine_id].name} "
                    f"approved by {payload.authorised_by}"
                )[:255],
                facility_id=item.facility_id,
                medicine_id=item.medicine_id,
                created_at=now_ts,
            )
        )

    db.commit()
    for item in items:
        db.refresh(item)

    return SubmitDraftsResponse(
        submitted_count=len(items),
        authorised_by=payload.authorised_by,
        items=[_to_draft_out(i, fac_map=fac_map, med_map=med_map) for i in items],
    )


def list_purchase_orders(
    db: Session,
    *,
    facility_id: str | None = None,
    medicine_id: str | None = None,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> PurchaseOrderListResponse:
    """List operational purchase orders newest-first without exposing internal simulator dates."""
    med_map = {m.id: m.name for m in db.scalars(select(Medicine)).all()}
    sup_map = {s.id: s.name for s in db.scalars(select(Supplier)).all()}

    stmt = select(PurchaseOrder).order_by(
        PurchaseOrder.ordered_date.desc(),
        PurchaseOrder.id.desc(),
    )
    if facility_id is not None:
        stmt = stmt.where(PurchaseOrder.facility_id == facility_id)
    if medicine_id is not None:
        stmt = stmt.where(PurchaseOrder.medicine_id == medicine_id)
    if status is not None:
        stmt = stmt.where(PurchaseOrder.status == status)

    rows = db.scalars(stmt).all()
    total = len(rows)
    sliced = rows[offset : offset + limit]
    return PurchaseOrderListResponse(
        total=total,
        limit=limit,
        offset=offset,
        items=[
            PurchaseOrderOut(
                id=po.id,
                order_number=po.order_number,
                facility_id=po.facility_id,
                medicine_id=po.medicine_id,
                medicine_name=med_map.get(po.medicine_id, po.medicine_id),
                supplier_id=po.supplier_id,
                supplier_name=sup_map.get(po.supplier_id, po.supplier_id),
                received_batch_id=po.received_batch_id,
                ordered_date=po.ordered_date,
                expected_delivery_date=po.expected_delivery_date,
                actual_delivery_date=po.actual_delivery_date,
                quantity_ordered=po.quantity_ordered,
                quantity_delivered=po.quantity_delivered,
                outstanding_quantity=_outstanding_po_units(po),
                status=po.status,
                created_at=po.created_at,
            )
            for po in sliced
        ],
    )

