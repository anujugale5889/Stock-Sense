"""Operational stockout risk watchlist and historical/open episode service."""

from __future__ import annotations

from datetime import date, timedelta
import math

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    Facility,
    InventoryBatch,
    Medicine,
    PurchaseOrder,
    StockoutEvent,
    StockTransfer,
    calculate_usable_stock,
)
from app.schemas.common import RiskTier
from app.schemas.stockouts import (
    StockoutEventItem,
    StockoutIntelligenceResponse,
    StockoutWatchlistItem,
)
from app.services.stock_metrics import (
    ApiDomainError,
    compute_trailing_uncensored_rates,
    derive_risk_tier,
)

RISK_SORT_ORDER = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3, None: 4}


def get_stockout_intelligence(
    db: Session,
    *,
    reference_date: date,
    facility_id: str | None = None,
    medicine_id: str | None = None,
    cause: str | None = None,
    risk_tier: RiskTier | None = None,
    open_only: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> StockoutIntelligenceResponse:
    """Return facility x medicine stockout watchlist and operational stockout episodes."""
    fac_map = {f.id: f for f in db.scalars(select(Facility).order_by(Facility.id)).all()}
    med_map = {m.id: m for m in db.scalars(select(Medicine).order_by(Medicine.id)).all()}

    if facility_id is not None and facility_id not in fac_map:
        raise ApiDomainError(
            status_code=404,
            code="facility_not_found",
            message=f"Unknown facility_id: {facility_id}",
        )
    if medicine_id is not None and medicine_id not in med_map:
        raise ApiDomainError(
            status_code=404,
            code="medicine_not_found",
            message=f"Unknown medicine_id: {medicine_id}",
        )

    all_batches = db.scalars(select(InventoryBatch)).all()
    batches_by_key: dict[tuple[str, str], list[InventoryBatch]] = {}
    for b in all_batches:
        batches_by_key.setdefault((b.facility_id, b.medicine_id), []).append(b)

    pending_in_map: dict[tuple[str, str], int] = {}
    for tr in db.scalars(
        select(StockTransfer).where(StockTransfer.status.in_(("authorised", "in_transit")))
    ).all():
        k = (tr.target_facility_id, tr.medicine_id)
        pending_in_map[k] = pending_in_map.get(k, 0) + tr.quantity

    delayed_pos_by_med: dict[str, list[str]] = {}
    for po in db.scalars(
        select(PurchaseOrder).where(
            PurchaseOrder.status == "delayed",
            PurchaseOrder.expected_delivery_date < reference_date,
        )
    ).all():
        delayed_pos_by_med.setdefault(po.medicine_id, []).append(po.order_number)

    open_events_by_key: dict[tuple[str, str], StockoutEvent] = {}
    for ev in db.scalars(
        select(StockoutEvent).where(
            StockoutEvent.end_date.is_(None),
            StockoutEvent.start_date <= reference_date,
        )
    ).all():
        open_events_by_key[(ev.facility_id, ev.medicine_id)] = ev

    rates = compute_trailing_uncensored_rates(db, reference_date=reference_date)

    watchlist: list[StockoutWatchlistItem] = []
    for fac in fac_map.values():
        if fac.facility_type != "phc" or not fac.is_active:
            continue
        if facility_id is not None and fac.id != facility_id:
            continue
        for med in med_map.values():
            if medicine_id is not None and med.id != medicine_id:
                continue
            key = (fac.id, med.id)
            usable = calculate_usable_stock(
                batches_by_key.get(key, ()),
                facility_id=fac.id,
                medicine_id=med.id,
                reference_date=reference_date,
            )
            pending_in = pending_in_map.get(key, 0)
            rate_raw, obs_days = rates.get(key, (None, 0))
            rate = round(rate_raw, 2) if rate_raw is not None else None
            days_left = (
                round(usable / rate_raw, 1) if (rate_raw is not None and rate_raw > 0) else None
            )
            depletion_dt = (
                reference_date + timedelta(days=math.floor(days_left))
                if days_left is not None
                else None
            )
            open_ev = open_events_by_key.get(key)
            tier = derive_risk_tier(
                usable_stock=usable,
                coverage_days=days_left,
                safety_buffer_days=med.safety_buffer_days,
                target_coverage_days=med.target_coverage_days,
                has_open_stockout=open_ev is not None,
            )
            if risk_tier is not None and tier != risk_tier:
                continue

            if open_ev is not None:
                explanation = f"Open stockout event since {open_ev.start_date.isoformat()} ({open_ev.cause})."
                rec_action = "Review emergency redistribution or create procurement draft."
            elif tier is None:
                explanation = (
                    f"Insufficient eligible baseline observations ({obs_days} day(s)) to compute coverage."
                )
                rec_action = "Monitor physical stock until >= 3 eligible observation days exist."
            elif tier == "Critical":
                delayed_list = delayed_pos_by_med.get(med.id)
                extra = f" Upstream delayed PO(s): {', '.join(delayed_list)}." if delayed_list else ""
                explanation = f"Coverage ({days_left}d) is below safety buffer ({med.safety_buffer_days}d).{extra}"
                rec_action = "Prioritize replenishment draft or depot redistribution."
            elif tier == "High":
                explanation = f"Coverage ({days_left}d) sits within high-watch band near {med.safety_buffer_days}d safety buffer."
                rec_action = "Schedule replenishment draft in next review cycle."
            elif tier == "Medium":
                explanation = f"Coverage ({days_left}d) is below target coverage ({med.target_coverage_days}d)."
                rec_action = "Monitor consumption and incoming transfers."
            else:
                explanation = f"Coverage ({days_left}d) meets or exceeds {med.target_coverage_days}d target."
                rec_action = "No immediate replenishment required."

            watchlist.append(
                StockoutWatchlistItem(
                    facility_id=fac.id,
                    facility_code=fac.code,
                    facility_name=fac.name,
                    medicine_id=med.id,
                    medicine_name=med.name,
                    category=med.category,
                    usable_stock=usable,
                    pending_in_units=pending_in,
                    trailing_daily_use=rate,
                    eligible_observation_days=obs_days,
                    days_of_stock=days_left,
                    depletion_estimate_date=depletion_dt,
                    safety_buffer_days=med.safety_buffer_days,
                    risk_tier=tier,
                    has_open_stockout=open_ev is not None,
                    explanation=explanation,
                    recommended_action=rec_action,
                )
            )

    watchlist.sort(
        key=lambda item: (
            RISK_SORT_ORDER[item.risk_tier],
            item.days_of_stock if item.days_of_stock is not None else 999999.0,
            item.facility_id,
            item.medicine_id,
        )
    )

    ev_stmt = select(StockoutEvent).order_by(
        StockoutEvent.end_date.is_(None).desc(),
        StockoutEvent.start_date.desc(),
        StockoutEvent.id.desc(),
    )
    if facility_id is not None:
        ev_stmt = ev_stmt.where(StockoutEvent.facility_id == facility_id)
    if medicine_id is not None:
        ev_stmt = ev_stmt.where(StockoutEvent.medicine_id == medicine_id)
    if cause is not None:
        ev_stmt = ev_stmt.where(StockoutEvent.cause == cause)
    if open_only:
        ev_stmt = ev_stmt.where(StockoutEvent.end_date.is_(None))

    all_events = db.scalars(ev_stmt).all()
    events_total = len(all_events)
    sliced_events = all_events[offset : offset + limit]

    return StockoutIntelligenceResponse(
        reference_date=reference_date,
        watchlist_total=len(watchlist),
        watchlist=watchlist,
        events_total=events_total,
        limit=limit,
        offset=offset,
        events=[
            StockoutEventItem(
                id=ev.id,
                facility_id=ev.facility_id,
                facility_code=fac_map[ev.facility_id].code,
                facility_name=fac_map[ev.facility_id].name,
                medicine_id=ev.medicine_id,
                medicine_name=med_map[ev.medicine_id].name,
                start_date=ev.start_date,
                end_date=ev.end_date,
                stockout_days=ev.stockout_days,
                estimated_unmet_units=ev.estimated_unmet_units,
                cause=ev.cause,
                notes=ev.notes,
                is_open=ev.end_date is None,
                created_at=ev.created_at,
            )
            for ev in sliced_events
        ],
    )
