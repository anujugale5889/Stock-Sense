"""Operational inter-facility redistribution recommendations and authorization workflow."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import math

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import (
    ActivityLog,
    Facility,
    InventoryBatch,
    Medicine,
    PurchaseOrder,
    StockTransfer,
    calculate_usable_stock,
)
from app.schemas.procurement import (
    CreateRecommendedTransferRequest,
    RedistributionRecommendationItem,
    RedistributionRecommendationsResponse,
    StockTransferListResponse,
    StockTransferOut,
    TransferDecisionRequest,
)
from app.services.procurement_service import (
    DEFAULT_TRANSIT_DAYS,
    TRANSFER_EXPIRY_SAFETY_MARGIN_DAYS,
)
from app.services.stock_metrics import (
    ApiDomainError,
    IncomingSupplySummary,
    assess_incoming_supply,
    compute_trailing_uncensored_rates,
    describe_incoming_supply,
)


def _to_transfer_out(tr: StockTransfer, *, med_map: dict[str, Medicine]) -> StockTransferOut:
    return StockTransferOut(
        id=tr.id,
        source_facility_id=tr.source_facility_id,
        target_facility_id=tr.target_facility_id,
        medicine_id=tr.medicine_id,
        medicine_name=med_map[tr.medicine_id].name,
        source_batch_id=tr.source_batch_id,
        destination_batch_id=tr.destination_batch_id,
        quantity=tr.quantity,
        status=tr.status,
        request_group_id=tr.request_group_id,
        authorised_by=tr.authorised_by,
        requested_at=tr.requested_at,
        authorised_at=tr.authorised_at,
        dispatched_at=tr.dispatched_at,
        completed_at=tr.completed_at,
    )


def get_redistribution_recommendations(
    db: Session,
    *,
    reference_date: date,
) -> RedistributionRecommendationsResponse:
    """Identify safe donor->recipient transfer opportunities respecting safety stock & expiry margin."""
    fac_map = {f.id: f for f in db.scalars(select(Facility).order_by(Facility.id)).all()}
    med_map = {m.id: m for m in db.scalars(select(Medicine).order_by(Medicine.id)).all()}
    batches = db.scalars(select(InventoryBatch)).all()

    batches_by_key: dict[tuple[str, str], list[InventoryBatch]] = {}
    for b in batches:
        batches_by_key.setdefault((b.facility_id, b.medicine_id), []).append(b)

    transfers_by_key: dict[tuple[str, str], list[StockTransfer]] = {}
    purchase_orders_by_key: dict[tuple[str, str], list[PurchaseOrder]] = {}
    recommended_out: dict[tuple[str, str], int] = {}
    for transfer in db.scalars(select(StockTransfer)).all():
        if transfer.requested_at.date() > reference_date:
            continue
        transfers_by_key.setdefault(
            (transfer.target_facility_id, transfer.medicine_id), []
        ).append(transfer)
        if transfer.status == "recommended" or (
            transfer.status in ("authorised", "in_transit")
            and (
                transfer.authorised_at is None
                or transfer.authorised_at.date() > reference_date
                or transfer.dispatched_at is None
                or transfer.dispatched_at.date() > reference_date
            )
        ):
            k_out = (transfer.source_facility_id, transfer.medicine_id)
            recommended_out[k_out] = (
                recommended_out.get(k_out, 0) + transfer.quantity
            )
    for po in db.scalars(select(PurchaseOrder)).all():
        purchase_orders_by_key.setdefault((po.facility_id, po.medicine_id), []).append(po)

    rates = compute_trailing_uncensored_rates(db, reference_date=reference_date)
    lot_remaining: dict[int, int] = {
        b.id: max(0, b.quantity_on_hand - b.quantity_reserved) for b in batches
    }
    recommendations: list[RedistributionRecommendationItem] = []

    for med in med_map.values():
        # Deficit PHCs below safety_buffer_days sorted most-urgent first
        deficits: list[
            tuple[Facility, int, float, float, int, IncomingSupplySummary]
        ] = []
        for fac in fac_map.values():
            if fac.facility_type != "phc" or not fac.is_active:
                continue
            rate_raw, _ = rates.get((fac.id, med.id), (None, 0))
            if rate_raw is None or rate_raw <= 0:
                continue
            usable = calculate_usable_stock(
                batches_by_key.get((fac.id, med.id), ()),
                facility_id=fac.id,
                medicine_id=med.id,
                reference_date=reference_date,
            )
            key = (fac.id, med.id)
            supply = assess_incoming_supply(
                usable_stock=usable,
                daily_rate=rate_raw,
                reference_date=reference_date,
                purchase_orders=purchase_orders_by_key.get(key, ()),
                transfers=transfers_by_key.get(key, ()),
            )
            pend = supply.available_before_depletion
            cov = (usable + pend) / rate_raw
            if cov < med.safety_buffer_days:
                transit = DEFAULT_TRANSIT_DAYS.get(fac.id, 1)
                need = max(
                    1,
                    math.ceil(rate_raw * (med.target_coverage_days + transit)) - usable - pend,
                )
                deficits.append((fac, usable, rate_raw, cov, need, supply))

        if not deficits:
            continue
        deficits.sort(key=lambda item: (item[4], item[0].id))

        # Track remaining safe donor surplus per (donor_fac, med) across multiple recipient deficits
        donor_surplus_remaining: dict[str, tuple[int, int, int]] = {}
        for src_fac in fac_map.values():
            if not src_fac.is_active:
                continue
            src_batches = batches_by_key.get((src_fac.id, med.id), ())
            src_usable = calculate_usable_stock(
                src_batches,
                facility_id=src_fac.id,
                medicine_id=med.id,
                reference_date=reference_date,
            )
            if src_usable <= 0:
                continue
            if src_fac.facility_type == "district_depot":
                safety_reserve = 0
            else:
                src_rate, _ = rates.get((src_fac.id, med.id), (None, 0))
                if src_rate is None or src_rate <= 0:
                    continue
                safety_reserve = math.ceil(src_rate * med.target_coverage_days)
            already_committed_rec = recommended_out.get((src_fac.id, med.id), 0)
            surplus = src_usable - safety_reserve - already_committed_rec
            if surplus > 0:
                donor_surplus_remaining[src_fac.id] = (src_usable, safety_reserve, surplus)

        for target_fac, t_usable, t_rate, t_cov, t_need, target_supply in deficits:
            transit = DEFAULT_TRANSIT_DAYS.get(target_fac.id, 1)
            min_expiry = reference_date + timedelta(
                days=transit + TRANSFER_EXPIRY_SAFETY_MARGIN_DAYS
            )

            best_donor: tuple[Facility, int, int, int, InventoryBatch, int] | None = None
            for src_fac_id, (src_usable, safety_reserve, rem_surplus) in donor_surplus_remaining.items():
                if src_fac_id == target_fac.id or rem_surplus <= 0:
                    continue
                src_fac = fac_map[src_fac_id]
                src_batches = batches_by_key.get((src_fac.id, med.id), ())

                eligible_lots = sorted(
                    [
                        b
                        for b in src_batches
                        if b.is_usable_on(reference_date)
                        and b.expiry_date > min_expiry
                        and lot_remaining.get(b.id, 0) > 0
                    ],
                    key=lambda b: (b.expiry_date, b.received_date, b.id),
                )
                if not eligible_lots:
                    continue
                lot = eligible_lots[0]
                lot_avail = lot_remaining[lot.id]
                transferable = min(rem_surplus, lot_avail, t_need)
                if transferable <= 0:
                    continue

                cand_rank = (
                    0 if src_fac.facility_type == "district_depot" else 1,
                    -transferable,
                    -rem_surplus,
                    lot.expiry_date,
                    src_fac.id,
                )
                if best_donor is None:
                    best_donor = (src_fac, src_usable, safety_reserve, transferable, lot, rem_surplus)
                    best_rank = cand_rank
                elif cand_rank < best_rank:
                    best_donor = (src_fac, src_usable, safety_reserve, transferable, lot, rem_surplus)
                    best_rank = cand_rank

            if best_donor is not None:
                src_fac, src_usable, safety_reserve, rec_qty, lot, rem_surplus = best_donor
                # Consume allocated units immediately so subsequent deficit PHCs cannot double-count them
                donor_surplus_remaining[src_fac.id] = (
                    src_usable,
                    safety_reserve,
                    rem_surplus - rec_qty,
                )
                lot_remaining[lot.id] = max(0, lot_remaining[lot.id] - rec_qty)
                recommendations.append(
                    RedistributionRecommendationItem(
                        source_facility_id=src_fac.id,
                        source_facility_code=src_fac.code,
                        source_facility_name=src_fac.name,
                        target_facility_id=target_fac.id,
                        target_facility_code=target_fac.code,
                        target_facility_name=target_fac.name,
                        medicine_id=med.id,
                        medicine_name=med.name,
                        source_usable_stock=src_usable,
                        source_reserved_buffer=safety_reserve,
                        source_transferable_units=rem_surplus,
                        target_usable_stock=t_usable,
                        target_pending_in=target_supply.pending_transfer_units,
                        target_trailing_daily_use=round(t_rate, 2),
                        target_coverage_days=round(t_cov, 1),
                        recommended_units=rec_qty,
                        eligible_fefo_batch_id=lot.id,
                        eligible_batch_number=lot.batch_number,
                        eligible_batch_expiry=lot.expiry_date,
                        safety_margin_days=TRANSFER_EXPIRY_SAFETY_MARGIN_DAYS,
                        explanation=(
                            f"{target_fac.name} is at {t_cov:.1f}d coverage (< {med.safety_buffer_days}d buffer). "
                            f"{describe_incoming_supply(target_supply)} "
                            f"{src_fac.name} has {rem_surplus} unallocated safe surplus units "
                            f"({src_usable} usable, {safety_reserve} reserve) on FEFO lot "
                            f"{lot.batch_number} expiring {lot.expiry_date.isoformat()} (> {TRANSFER_EXPIRY_SAFETY_MARGIN_DAYS}d margin)."
                        ),
                    )
                )

    recommendations.sort(
        key=lambda r: (r.target_coverage_days, r.target_facility_id, r.medicine_id)
    )
    return RedistributionRecommendationsResponse(
        reference_date=reference_date,
        total=len(recommendations),
        items=recommendations,
    )


def list_transfers(
    db: Session,
    *,
    status: str | None = None,
    source_facility_id: str | None = None,
    target_facility_id: str | None = None,
    medicine_id: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> StockTransferListResponse:
    """List inter-facility transfers newest-first."""
    med_map = {m.id: m for m in db.scalars(select(Medicine)).all()}
    stmt = select(StockTransfer).order_by(
        StockTransfer.requested_at.desc(),
        StockTransfer.id.desc(),
    )
    if status is not None:
        stmt = stmt.where(StockTransfer.status == status)
    if source_facility_id is not None:
        stmt = stmt.where(StockTransfer.source_facility_id == source_facility_id)
    if target_facility_id is not None:
        stmt = stmt.where(StockTransfer.target_facility_id == target_facility_id)
    if medicine_id is not None:
        stmt = stmt.where(StockTransfer.medicine_id == medicine_id)

    total = db.scalar(
        select(func.count()).select_from(stmt.order_by(None).subquery())
    ) or 0
    sliced = db.scalars(stmt.limit(limit).offset(offset)).all()
    return StockTransferListResponse(
        total=total,
        limit=limit,
        offset=offset,
        items=[_to_transfer_out(tr, med_map=med_map) for tr in sliced],
    )


def _validate_transfer_feasibility(
    db: Session,
    *,
    source_facility: Facility,
    target_facility_id: str,
    medicine: Medicine,
    quantity: int,
    reference_date: date,
    error_status: int,
    exclude_transfer_id: int | None = None,
) -> InventoryBatch:
    """Validate donor FEFO eligible batch stock and safety reserve accounting for pending recommended transfers."""
    transit = DEFAULT_TRANSIT_DAYS.get(target_facility_id, 1)
    min_expiry = reference_date + timedelta(days=transit + TRANSFER_EXPIRY_SAFETY_MARGIN_DAYS)

    src_batches = db.scalars(
        select(InventoryBatch)
        .where(
            InventoryBatch.facility_id == source_facility.id,
            InventoryBatch.medicine_id == medicine.id,
            InventoryBatch.status == "active",
            InventoryBatch.expiry_date > min_expiry,
        )
        .order_by(InventoryBatch.expiry_date.asc(), InventoryBatch.received_date.asc(), InventoryBatch.id.asc())
    ).all()

    pending_rec_qty = sum(
        tr.quantity
        for tr in db.scalars(
            select(StockTransfer).where(
                StockTransfer.source_facility_id == source_facility.id,
                StockTransfer.medicine_id == medicine.id,
                StockTransfer.status == "recommended",
            )
        ).all()
        if exclude_transfer_id is None or tr.id != exclude_transfer_id
    )

    chosen_batch = next(
        (b for b in src_batches if (b.quantity_on_hand - b.quantity_reserved) >= quantity),
        None,
    )
    if chosen_batch is None:
        raise ApiDomainError(
            status_code=error_status,
            code="insufficient_eligible_donor_stock",
            message=(
                f"No single active batch at {source_facility.id} has >= {quantity} unreserved units "
                f"exceeding expiry margin ({min_expiry.isoformat()})."
            ),
        )

    total_eligible_unreserved = sum(max(0, b.quantity_on_hand - b.quantity_reserved) for b in src_batches)
    if total_eligible_unreserved - pending_rec_qty < quantity:
        raise ApiDomainError(
            status_code=error_status,
            code="insufficient_eligible_donor_stock",
            message=(
                f"Eligible unreserved stock at {source_facility.id} ({total_eligible_unreserved} units) minus "
                f"{pending_rec_qty} already-recommended units leaves insufficient capacity for {quantity} units."
            ),
        )

    if source_facility.facility_type == "phc":
        rates = compute_trailing_uncensored_rates(db, reference_date=reference_date)
        src_rate, _ = rates.get((source_facility.id, medicine.id), (None, 0))
        if src_rate is None or src_rate <= 0:
            raise ApiDomainError(
                status_code=error_status,
                code="donor_demand_unknown",
                message=f"Cannot validate safety reserve at donor PHC {source_facility.id} without demand baseline.",
            )
        all_src_batches = db.scalars(
            select(InventoryBatch).where(
                InventoryBatch.facility_id == source_facility.id,
                InventoryBatch.medicine_id == medicine.id,
            )
        ).all()
        src_usable = calculate_usable_stock(
            all_src_batches,
            facility_id=source_facility.id,
            medicine_id=medicine.id,
            reference_date=reference_date,
        )
        safety_reserve = math.ceil(src_rate * medicine.target_coverage_days)
        if src_usable - pending_rec_qty - quantity < safety_reserve:
            raise ApiDomainError(
                status_code=error_status,
                code="violates_donor_safety_stock",
                message=(
                    f"Transfer of {quantity} units (with {pending_rec_qty} pending recommended) would drop "
                    f"{source_facility.id} below its {safety_reserve}-unit target safety reserve."
                ),
            )
    return chosen_batch


def create_recommended_transfer(
    db: Session,
    *,
    payload: CreateRecommendedTransferRequest,
    reference_date: date,
) -> StockTransferOut:
    """Create a 'recommended' transfer request without reserving or moving physical stock yet."""
    if payload.source_facility_id == payload.target_facility_id:
        raise ApiDomainError(
            status_code=400,
            code="invalid_transfer_facilities",
            message="Source and target facilities must be distinct.",
        )

    fac_map = {f.id: f for f in db.scalars(select(Facility)).all()}
    med_map = {m.id: m for m in db.scalars(select(Medicine)).all()}
    if payload.source_facility_id not in fac_map or payload.target_facility_id not in fac_map:
        raise ApiDomainError(
            status_code=404,
            code="facility_not_found",
            message="Source or target facility_id was not found.",
        )
    if payload.medicine_id not in med_map:
        raise ApiDomainError(
            status_code=404,
            code="medicine_not_found",
            message=f"Unknown medicine_id: {payload.medicine_id}",
        )

    _validate_transfer_feasibility(
        db,
        source_facility=fac_map[payload.source_facility_id],
        target_facility_id=payload.target_facility_id,
        medicine=med_map[payload.medicine_id],
        quantity=payload.quantity,
        reference_date=reference_date,
        error_status=422,
    )

    now_ts = datetime.now(timezone.utc)
    tr = StockTransfer(
        source_facility_id=payload.source_facility_id,
        target_facility_id=payload.target_facility_id,
        medicine_id=payload.medicine_id,
        source_batch_id=None,
        destination_batch_id=None,
        quantity=payload.quantity,
        status="recommended",
        request_group_id=f"REQ-OP-{now_ts.strftime('%y%m%d%H%M%S')}",
        authorised_by=None,
        requested_at=now_ts,
        authorised_at=None,
        dispatched_at=None,
        completed_at=None,
    )
    db.add(tr)
    db.flush()
    db.add(
        ActivityLog(
            event_type="transfer_recommended",
            title="Transfer recommended",
            detail=(
                f"{payload.quantity} units · {med_map[payload.medicine_id].name} "
                f"({payload.source_facility_id} -> {payload.target_facility_id}) by {payload.requested_by}"
            )[:255],
            facility_id=payload.target_facility_id,
            medicine_id=payload.medicine_id,
            created_at=now_ts,
        )
    )
    db.commit()
    db.refresh(tr)
    return _to_transfer_out(tr, med_map=med_map)


def authorise_transfer(
    db: Session,
    *,
    transfer_id: int,
    payload: TransferDecisionRequest,
    reference_date: date,
) -> StockTransferOut:
    """Explicitly authorize a recommended transfer, allocating & reserving an eligible FEFO batch."""
    tr = db.get(StockTransfer, transfer_id)
    if tr is None:
        raise ApiDomainError(
            status_code=404,
            code="transfer_not_found",
            message=f"StockTransfer id={transfer_id} was not found.",
        )
    if tr.status != "recommended":
        raise ApiDomainError(
            status_code=409,
            code="transfer_not_authorisable",
            message=f"Transfer id={transfer_id} cannot be authorised from status={tr.status!r}.",
        )

    med_map = {m.id: m for m in db.scalars(select(Medicine)).all()}
    src_fac = db.get(Facility, tr.source_facility_id)
    assert src_fac is not None

    chosen_batch = _validate_transfer_feasibility(
        db,
        source_facility=src_fac,
        target_facility_id=tr.target_facility_id,
        medicine=med_map[tr.medicine_id],
        quantity=tr.quantity,
        reference_date=reference_date,
        error_status=409,
        exclude_transfer_id=tr.id,
    )

    now_ts = datetime.now(timezone.utc)
    chosen_batch.quantity_reserved += tr.quantity
    chosen_batch.updated_at = now_ts

    tr.source_batch_id = chosen_batch.id
    tr.status = "authorised"
    tr.authorised_by = payload.authorised_by
    tr.authorised_at = now_ts

    db.add(
        ActivityLog(
            event_type="transfer_authorised",
            title="Transfer authorised",
            detail=(
                f"{tr.quantity} units · {med_map[tr.medicine_id].name} reserved from {chosen_batch.batch_number} "
                f"by {payload.authorised_by}"
            )[:255],
            facility_id=tr.source_facility_id,
            medicine_id=tr.medicine_id,
            created_at=now_ts,
        )
    )
    db.commit()
    db.refresh(tr)
    return _to_transfer_out(tr, med_map=med_map)


def reject_transfer(
    db: Session,
    *,
    transfer_id: int,
    payload: TransferDecisionRequest,
) -> StockTransferOut:
    """Reject a recommended or authorised transfer, releasing any reserved source batch units."""
    tr = db.get(StockTransfer, transfer_id)
    if tr is None:
        raise ApiDomainError(
            status_code=404,
            code="transfer_not_found",
            message=f"StockTransfer id={transfer_id} was not found.",
        )
    if tr.status not in ("recommended", "authorised"):
        raise ApiDomainError(
            status_code=409,
            code="transfer_not_rejectable",
            message=f"Transfer id={transfer_id} cannot be rejected from status={tr.status!r}.",
        )

    now_ts = datetime.now(timezone.utc)
    if tr.status == "authorised" and tr.source_batch_id is not None:
        src_batch = db.get(InventoryBatch, tr.source_batch_id)
        if src_batch is not None:
            src_batch.quantity_reserved = max(0, src_batch.quantity_reserved - tr.quantity)
            src_batch.updated_at = now_ts

    tr.status = "rejected"
    tr.authorised_by = payload.authorised_by

    med_map = {m.id: m for m in db.scalars(select(Medicine)).all()}
    extra = f" · {payload.notes}" if payload.notes else ""
    db.add(
        ActivityLog(
            event_type="transfer_rejected",
            title="Transfer rejected",
            detail=f"Transfer #{tr.id} rejected by {payload.authorised_by}{extra}"[:255],
            facility_id=tr.source_facility_id,
            medicine_id=tr.medicine_id,
            created_at=now_ts,
        )
    )
    db.commit()
    db.refresh(tr)
    return _to_transfer_out(tr, med_map=med_map)

