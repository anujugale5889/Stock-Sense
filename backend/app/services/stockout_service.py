"""Operational stockout risk watchlist and historical/open episode service."""

from __future__ import annotations

from datetime import date, timedelta
import math

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.db.models import (
    Facility,
    InventoryBatch,
    Medicine,
    PurchaseOrder,
    StockoutEvent,
    StockTransfer,
    Supplier,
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
    assess_incoming_supply,
    compute_trailing_uncensored_rates,
    describe_incoming_supply,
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
    sup_map = {s.id: s for s in db.scalars(select(Supplier).order_by(Supplier.id)).all()}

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

    transfers_by_key: dict[tuple[str, str], list[StockTransfer]] = {}
    for tr in db.scalars(
        select(StockTransfer)
    ).all():
        transfers_by_key.setdefault((tr.target_facility_id, tr.medicine_id), []).append(tr)

    purchase_orders_by_key: dict[tuple[str, str], list[PurchaseOrder]] = {}
    for po in db.scalars(select(PurchaseOrder)).all():
        purchase_orders_by_key.setdefault((po.facility_id, po.medicine_id), []).append(po)

    open_events_by_key: dict[tuple[str, str], StockoutEvent] = {}
    for ev in db.scalars(
        select(StockoutEvent)
        .where(
            StockoutEvent.start_date <= reference_date,
            or_(StockoutEvent.end_date.is_(None), StockoutEvent.end_date >= reference_date),
        )
        .order_by(StockoutEvent.start_date.desc(), StockoutEvent.id.desc())
    ).all():
        open_events_by_key.setdefault((ev.facility_id, ev.medicine_id), ev)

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
            rate_raw, obs_days = rates.get(key, (None, 0))
            supply = assess_incoming_supply(
                usable_stock=usable,
                daily_rate=rate_raw,
                reference_date=reference_date,
                purchase_orders=purchase_orders_by_key.get(key, ()),
                transfers=transfers_by_key.get(key, ()),
            )
            pending_in = supply.pending_transfer_units
            net_incoming = supply.available_before_depletion
            sup = sup_map.get(med.preferred_supplier_id)
            lead_time_days = sup.expected_lead_time_days if sup is not None else None
            rate = round(rate_raw, 2) if rate_raw is not None else None
            days_left = (
                round(usable / rate_raw, 1) if (rate_raw is not None and rate_raw > 0) else None
            )
            eff_cov = (
                round((usable + net_incoming) / rate_raw, 1)
                if (rate_raw is not None and rate_raw > 0)
                else None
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
                effective_coverage_days=eff_cov,
                confirmed_incoming_units=net_incoming,
                supplier_lead_time_days=lead_time_days,
                zero_stock_is_critical=(
                    rate_raw is not None
                    or any(
                        batch.received_date <= reference_date
                        for batch in batches_by_key.get(key, ())
                    )
                ),
            )
            if risk_tier is not None and tier != risk_tier:
                continue

            lt_note = f"supplier lead time {lead_time_days}d" if lead_time_days is not None else "lead time N/A"
            supply_context = (
                f"{usable} usable units; {lt_note}. {describe_incoming_supply(supply)}"
            )

            if open_ev is not None:
                explanation = (
                    f"Open stockout event since {open_ev.start_date.isoformat()} ({open_ev.cause}); "
                    f"{supply_context}"
                )
                rec_action = "Expedite emergency depot/peer transfer or follow up open purchase order."
            elif tier is None:
                explanation = (
                    f"Insufficient eligible baseline observations ({obs_days} day(s)); {supply_context}"
                )
                rec_action = "Monitor physical stock until >= 3 eligible observation days exist."
            elif tier == "Critical":
                if usable == 0:
                    demand_note = (
                        f" Demand estimate unavailable ({obs_days} eligible observation days)."
                        if rate_raw is None
                        else f" Estimated use is {rate:.1f} units/day from {obs_days} eligible days."
                    )
                    explanation = (
                        f"Zero usable stock is a physical supply emergency.{demand_note} "
                        f"{supply_context}"
                    )
                    rec_action = (
                        "Escalate immediate physical replenishment; do not infer a quantity when demand evidence is insufficient."
                        if rate_raw is None
                        else "Prioritize immediate depot redistribution or emergency purchase draft."
                    )
                else:
                    explanation = (
                        f"On-hand coverage ({days_left}d at {rate:.1f}/d) is below "
                        f"{med.safety_buffer_days}d safety buffer without sufficient arrivals before depletion "
                        f"({eff_cov}d effective cover); {supply_context}"
                    )
                    rec_action = "Prioritize immediate depot redistribution or emergency purchase draft."
            elif tier == "High":
                if days_left is not None and days_left < med.safety_buffer_days and net_incoming > 0:
                    explanation = (
                        f"On-hand coverage ({days_left}d) is below {med.safety_buffer_days}d safety buffer, "
                        f"partially mitigated by incoming supply ({eff_cov}d effective cover); {supply_context}"
                    )
                    rec_action = "Track estimated transfer/PO arrival closely and hold a contingency buffer."
                elif (
                    net_incoming == 0
                    and lead_time_days is not None
                    and days_left is not None
                    and days_left < lead_time_days
                ):
                    explanation = (
                        f"On-hand coverage ({days_left}d) is shorter than supplier lead time ({lead_time_days}d) "
                        f"with zero arrivals estimated before depletion; {supply_context}"
                    )
                    rec_action = "Create replenishment draft or depot transfer before stock falls below buffer."
                else:
                    explanation = (
                        f"On-hand coverage ({days_left}d at {rate:.1f}/d) sits near {med.safety_buffer_days}d "
                        f"safety buffer; {supply_context}"
                    )
                    rec_action = "Schedule replenishment draft in next review cycle."
            elif tier == "Medium":
                explanation = (
                    f"On-hand coverage ({days_left}d) is below {med.target_coverage_days}d target; {supply_context}"
                )
                rec_action = "Monitor daily consumption and confirm pipeline arrivals stay on schedule."
            else:
                explanation = (
                    f"On-hand coverage ({days_left}d) meets or exceeds {med.target_coverage_days}d target; {supply_context}"
                )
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

    events_total = db.scalar(
        select(func.count()).select_from(ev_stmt.order_by(None).subquery())
    ) or 0
    sliced_events = db.scalars(ev_stmt.limit(limit).offset(offset)).all()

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
