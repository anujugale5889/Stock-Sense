"""Operational replenishment recommendations, draft management, and PO visibility."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
import math

from sqlalchemy import func, select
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
from app.services.stock_metrics import (
    ApiDomainError,
    DEFAULT_TRANSIT_DAYS,
    IncomingSupplySummary,
    assess_incoming_supply,
    compute_trailing_uncensored_rates,
    describe_incoming_supply,
    outstanding_po_quantity,
)

TRANSFER_EXPIRY_SAFETY_MARGIN_DAYS = 7
DEPOT_ID = "depot-01"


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

    purchase_orders_by_key: dict[tuple[str, str], list[PurchaseOrder]] = {}
    for po in db.scalars(select(PurchaseOrder)).all():
        purchase_orders_by_key.setdefault((po.facility_id, po.medicine_id), []).append(po)
    transfers_by_key: dict[tuple[str, str], list[StockTransfer]] = {}
    for transfer in db.scalars(select(StockTransfer)).all():
        transfers_by_key.setdefault(
            (transfer.target_facility_id, transfer.medicine_id), []
        ).append(transfer)

    open_drafts = db.scalars(
        select(ProcurementDraftItem).where(
            ProcurementDraftItem.status == "draft",
            ProcurementDraftItem.updated_at
            < datetime.combine(reference_date + timedelta(days=1), time.min),
        )
    ).all()
    open_draft_by_key = {(d.facility_id, d.medicine_id): d for d in open_drafts}
    depot_draft_alloc_by_key: dict[tuple[str, str], int] = {}
    for d in open_drafts:
        if d.action_type == "redistribution" and d.source_facility_id == DEPOT_ID:
            k = (d.facility_id, d.medicine_id)
            depot_draft_alloc_by_key[k] = depot_draft_alloc_by_key.get(k, 0) + d.draft_units

    rates = compute_trailing_uncensored_rates(db, reference_date=reference_date)
    candidates: list[
        tuple[float, Facility, Medicine, int, float, IncomingSupplySummary]
    ] = []

    for fac in fac_map.values():
        if fac.facility_type != "phc" or not fac.is_active:
            continue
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
            supply = assess_incoming_supply(
                usable_stock=usable,
                daily_rate=rate_raw,
                reference_date=reference_date,
                purchase_orders=purchase_orders_by_key.get(key, ()),
                transfers=transfers_by_key.get(key, ()),
            )
            net_pos = usable + supply.available_before_depletion
            cov = net_pos / rate_raw
            if cov >= med.safety_buffer_days:
                continue
            candidates.append((cov, fac, med, usable, rate_raw, supply))

    # Deterministic priority order before sequential depot earmarking (prevents double allocation)
    candidates.sort(key=lambda item: (item[0], item[1].id, item[2].id))
    depot_lot_remaining: dict[int, int] = {
        b.id: max(0, b.quantity_on_hand - b.quantity_reserved)
        for batches_list in depot_batches_by_med.values()
        for b in batches_list
    }
    # Deduct units already committed to open depot-redistribution drafts in FEFO order
    for (draft_fac_id, draft_med_id), draft_qty in sorted(depot_draft_alloc_by_key.items()):
        draft_transit = DEFAULT_TRANSIT_DAYS.get(draft_fac_id, 1)
        draft_min_exp = reference_date + timedelta(
            days=draft_transit + TRANSFER_EXPIRY_SAFETY_MARGIN_DAYS
        )
        need_deduct = draft_qty
        for b in sorted(
            depot_batches_by_med.get(draft_med_id, ()),
            key=lambda lot: (lot.expiry_date, lot.received_date, lot.id),
        ):
            if need_deduct <= 0:
                break
            if b.expiry_date > draft_min_exp and depot_lot_remaining.get(b.id, 0) > 0:
                take = min(need_deduct, depot_lot_remaining[b.id])
                depot_lot_remaining[b.id] -= take
                need_deduct -= take

    raw_items: list[ProcurementRecommendationItem] = []
    for cov, fac, med, usable, rate_raw, supply in candidates:
        key = (fac.id, med.id)
        transit_days = DEFAULT_TRANSIT_DAYS.get(fac.id, 1)
        net_pos = usable + supply.available_before_depletion
        sup = sup_map[med.preferred_supplier_id]
        min_expiry = reference_date + timedelta(
            days=transit_days + TRANSFER_EXPIRY_SAFETY_MARGIN_DAYS
        )
        eligible_depot_lots = sorted(
            [
                b
                for b in depot_batches_by_med.get(med.id, ())
                if b.expiry_date > min_expiry and depot_lot_remaining.get(b.id, 0) > 0
            ],
            key=lambda b: (b.expiry_date, b.received_date, b.id),
        )
        depot_avail = sum(depot_lot_remaining[b.id] for b in eligible_depot_lots)
        q_red = max(0, math.ceil(rate_raw * (med.target_coverage_days + transit_days)) - net_pos)
        q_po = max(
            0,
            math.ceil(
                rate_raw
                * (med.target_coverage_days + sup.expected_lead_time_days + transit_days)
            )
            - net_pos,
        )
        existing_draft = open_draft_by_key.get(key)
        draft_prefix = (
            f"Open draft #{existing_draft.id} ({existing_draft.draft_units} units) pending submission. "
            if existing_draft is not None
            else ""
        )

        if q_red > 0 and depot_avail >= q_red:
            action_type = "redistribution"
            source_fac = DEPOT_ID
            rec_units = min(999_999, q_red)
            # Earmark depot units across eligible FEFO lots only for this selected redistribution
            to_reserve = rec_units
            for b in eligible_depot_lots:
                if to_reserve <= 0:
                    break
                take = min(to_reserve, depot_lot_remaining[b.id])
                depot_lot_remaining[b.id] -= take
                to_reserve -= take
            reason = (
                f"{draft_prefix}Net position ({net_pos} units; {cov:.1f}d coverage) is below "
                f"{med.safety_buffer_days}d buffer; {describe_incoming_supply(supply)} "
                f"Unallocated eligible depot stock ({depot_avail} units) covers replenishment "
                f"to {med.target_coverage_days}d target."
            )
        elif q_po > 0:
            action_type = "purchase"
            source_fac = None
            rec_units = min(999_999, q_po)
            reason = (
                f"{draft_prefix}Net position ({net_pos} units; {cov:.1f}d coverage) is below "
                f"{med.safety_buffer_days}d buffer; {describe_incoming_supply(supply)} "
                f"Remaining eligible depot stock ({depot_avail}) cannot cover {q_red} units; "
                f"supplier PO via {sup.name} accounts for {sup.expected_lead_time_days}d lead time."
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
                incoming_transfer_units=supply.pending_transfer_units,
                outstanding_po_units=supply.outstanding_purchase_order_units,
                net_position=net_pos,
                trailing_daily_use=round(rate_raw, 2),
                coverage_days=round(cov, 1),
                safety_buffer_days=med.safety_buffer_days,
                target_coverage_days=med.target_coverage_days,
                recommended_units=rec_units,
                depot_available_units=depot_avail,
                explanation=reason,
                existing_draft_id=existing_draft.id if existing_draft is not None else None,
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

    total = db.scalar(
        select(func.count()).select_from(stmt.order_by(None).subquery())
    ) or 0
    sliced = db.scalars(stmt.limit(limit).offset(offset)).all()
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
                outstanding_quantity=outstanding_po_quantity(po),
                status=po.status,
                created_at=po.created_at,
            )
            for po in sliced
        ],
    )

