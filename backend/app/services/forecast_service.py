"""Operational consumption history and heuristic baseline demand forecasting service."""

from __future__ import annotations

from datetime import date, timedelta
import math

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.models import DailyConsumption, Facility, Medicine, StockoutEvent
from app.schemas.forecast import (
    ConsumptionPoint,
    ConsumptionSeriesResponse,
    ForecastPoint,
    ForecastResponse,
)
from app.services.stock_metrics import (
    MIN_UNCENSORED_OBSERVATIONS,
    TRAILING_DEMAND_WINDOW_DAYS,
    ApiDomainError,
    assess_baseline_eligibility,
)

RESIDUAL_CENSORING_NOTE = (
    "Observation eligibility uses conservative operational heuristics (PHC clinic, "
    "usable_closing_stock > 0, no overlapping StockoutEvent, and non-depleted prior day). "
    "These heuristics cannot prove demand was uncensored (for example, mid-day stockouts "
    "before closing replenishment or unobserved walk-away demand)."
)


def get_consumption_history(
    db: Session,
    *,
    facility_id: str | None = None,
    medicine_id: str | None = None,
    days: int = 30,
    reference_date: date | None = None,
) -> ConsumptionSeriesResponse:
    """Return historical daily consumption series up to reference_date with eligibility flags."""
    eff_ref = reference_date or settings.snapshot_date
    start_d = eff_ref - timedelta(days=days - 1)
    fetch_start = start_d - timedelta(days=1)

    fac_map = {f.id: f for f in db.scalars(select(Facility)).all()}
    med_map = {m.id: m for m in db.scalars(select(Medicine)).all()}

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

    stmt = (
        select(DailyConsumption)
        .where(DailyConsumption.date >= fetch_start, DailyConsumption.date <= eff_ref)
        .order_by(DailyConsumption.date, DailyConsumption.facility_id, DailyConsumption.medicine_id)
    )
    if facility_id is not None:
        stmt = stmt.where(DailyConsumption.facility_id == facility_id)
    if medicine_id is not None:
        stmt = stmt.where(DailyConsumption.medicine_id == medicine_id)

    rows = db.scalars(stmt).all()
    fac_types = {fid: fac.facility_type for fid, fac in fac_map.items()}
    stockouts_by_key: dict[tuple[str, str], list[tuple[date, date | None]]] = {}
    for ev in db.scalars(select(StockoutEvent).where(StockoutEvent.start_date <= eff_ref)).all():
        stockouts_by_key.setdefault((ev.facility_id, ev.medicine_id), []).append(
            (ev.start_date, ev.end_date)
        )

    assessed = assess_baseline_eligibility(
        rows=list(rows),
        facility_types=fac_types,
        stockouts_by_key=stockouts_by_key,
        window_start=start_d,
        reference_date=eff_ref,
    )

    items = [
        ConsumptionPoint(
            date=r.date,
            facility_id=r.facility_id,
            medicine_id=r.medicine_id,
            units_dispensed=r.units_dispensed,
            closing_stock=r.closing_stock,
            usable_closing_stock=r.usable_closing_stock,
            receipts=r.receipts,
            transfers_in=r.transfers_in,
            transfers_out=r.transfers_out,
            adjustment_losses=r.adjustment_losses,
            is_eligible_baseline_obs=eligible,
            exclusion_reason=reason,
        )
        for r, eligible, reason in assessed
    ]
    return ConsumptionSeriesResponse(
        facility_id=facility_id,
        medicine_id=medicine_id,
        start_date=start_d,
        end_date=eff_ref,
        total=len(items),
        items=items,
    )


def compute_operational_baseline_forecast(
    db: Session,
    *,
    medicine_id: str | None = None,
    facility_id: str | None = None,
    history_days: int = 30,
    horizon_days: int = 7,
    reference_date: date | None = None,
) -> ForecastResponse:
    """Compute a strictly operational trailing baseline forecast with stale-snapshot controls."""
    latest_daily_date = db.scalar(select(func.max(DailyConsumption.date)))
    current_cal = date.today()
    eff_ref = reference_date if reference_date is not None else (latest_daily_date or settings.snapshot_date)

    fac_map = {f.id: f for f in db.scalars(select(Facility)).all()}
    med_map = {m.id: m for m in db.scalars(select(Medicine)).all()}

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

    med_name = med_map[medicine_id].name if medicine_id else "All Essential Medicines (Network)"
    fac_name = fac_map[facility_id].name if facility_id else "All PHCs (Network Dispensing)"

    staleness_days = max(0, (current_cal - latest_daily_date).days) if latest_daily_date else 0
    is_stale = latest_daily_date is None or staleness_days > 0
    stale_warning: str | None = None
    if latest_daily_date is None:
        stale_warning = "No historical DailyConsumption data exists in the database."
    elif is_stale:
        stale_warning = (
            f"Historical consumption data ends on {latest_daily_date.isoformat()} "
            f"({staleness_days} days behind {current_cal.isoformat()}). "
            "Projections represent an operational historical snapshot baseline, not a live current-week forecast."
        )

    # Pull sufficient history (max(history_days, TRAILING_DEMAND_WINDOW_DAYS)) <= eff_ref
    lookback = max(history_days, TRAILING_DEMAND_WINDOW_DAYS)
    baseline_start = eff_ref - timedelta(days=TRAILING_DEMAND_WINDOW_DAYS - 1)
    history_start = eff_ref - timedelta(days=history_days - 1)
    fetch_start = eff_ref - timedelta(days=lookback)

    stmt = (
        select(DailyConsumption)
        .where(DailyConsumption.date >= fetch_start, DailyConsumption.date <= eff_ref)
        .order_by(DailyConsumption.date, DailyConsumption.facility_id, DailyConsumption.medicine_id)
    )
    if facility_id is not None:
        stmt = stmt.where(DailyConsumption.facility_id == facility_id)
    if medicine_id is not None:
        stmt = stmt.where(DailyConsumption.medicine_id == medicine_id)

    rows = db.scalars(stmt).all()
    fac_types = {fid: fac.facility_type for fid, fac in fac_map.items()}
    stockouts_by_key: dict[tuple[str, str], list[tuple[date, date | None]]] = {}
    for ev in db.scalars(select(StockoutEvent).where(StockoutEvent.start_date <= eff_ref)).all():
        stockouts_by_key.setdefault((ev.facility_id, ev.medicine_id), []).append(
            (ev.start_date, ev.end_date)
        )

    assessed = assess_baseline_eligibility(
        rows=list(rows),
        facility_types=fac_types,
        stockouts_by_key=stockouts_by_key,
        window_start=eff_ref - timedelta(days=lookback - 1),
        reference_date=eff_ref,
    )

    # Historical daily chart points aggregated across selected scope over history_days
    by_day_hist: dict[date, dict[str, int]] = {}
    for r, eligible, reason in assessed:
        if r.date < history_start:
            continue
        if fac_types.get(r.facility_id) != "phc":
            continue
        b = by_day_hist.setdefault(
            r.date,
            {
                "dispensed": 0,
                "closing": 0,
                "usable": 0,
                "receipts": 0,
                "t_in": 0,
                "t_out": 0,
                "losses": 0,
                "ineligible": 0,
                "stockout": 0,
            },
        )
        b["dispensed"] += r.units_dispensed
        b["closing"] += r.closing_stock
        b["usable"] += r.usable_closing_stock
        b["receipts"] += r.receipts
        b["t_in"] += r.transfers_in
        b["t_out"] += r.transfers_out
        b["losses"] += r.adjustment_losses
        if not eligible:
            b["ineligible"] += 1
            if reason == "stockout_event_overlap":
                b["stockout"] += 1

    historical_series = [
        ConsumptionPoint(
            date=d,
            facility_id=facility_id or "network-phc",
            medicine_id=medicine_id or "all",
            units_dispensed=vals["dispensed"],
            closing_stock=vals["closing"],
            usable_closing_stock=vals["usable"],
            receipts=vals["receipts"],
            transfers_in=vals["t_in"],
            transfers_out=vals["t_out"],
            adjustment_losses=vals["losses"],
            is_eligible_baseline_obs=(vals["ineligible"] == 0),
            exclusion_reason="partial_scope_censored" if vals["ineligible"] > 0 else None,
        )
        for d, vals in sorted(by_day_hist.items())
    ]

    # Compute trailing 28-day eligible baseline per (phc, med) series
    series_eligible: dict[tuple[str, str], list[tuple[date, int]]] = {}
    eligible_day_dates: set[date] = set()
    excluded_days = 0
    excluded_stockout = 0
    excluded_recovery = 0
    for r, eligible, reason in assessed:
        if r.date < baseline_start or fac_types.get(r.facility_id) != "phc":
            continue
        if eligible:
            series_eligible.setdefault((r.facility_id, r.medicine_id), []).append(
                (r.date, int(r.units_dispensed))
            )
            eligible_day_dates.add(r.date)
        else:
            excluded_days += 1
            if reason in ("zero_usable_closing_stock", "stockout_event_overlap"):
                excluded_stockout += 1
            elif reason == "post_stockout_recovery_boundary":
                excluded_recovery += 1

    eligible_series_rates: dict[tuple[str, str], float] = {}
    weekday_totals: dict[int, list[float]] = {w: [] for w in range(7)}
    daily_scope_totals: dict[date, int] = {}

    for key, pts in series_eligible.items():
        if len(pts) >= MIN_UNCENSORED_OBSERVATIONS:
            mean_rate = sum(v for _, v in pts) / len(pts)
            eligible_series_rates[key] = mean_rate
            if mean_rate > 0:
                for d, v in pts:
                    weekday_totals[d.weekday()].append(v / mean_rate)
            for d, v in pts:
                daily_scope_totals[d] = daily_scope_totals.get(d, 0) + v

    # Empirical historical comparison over requested history_days window (PHC dispensing only)
    hist_raw_by_day: dict[date, int] = {}
    hist_elig_by_day: dict[date, int] = {}
    hist_elig_series: dict[tuple[str, str], list[int]] = {}
    for r, eligible, _reason in assessed:
        if r.date < history_start or fac_types.get(r.facility_id) != "phc":
            continue
        hist_raw_by_day[r.date] = hist_raw_by_day.get(r.date, 0) + int(r.units_dispensed)
        if eligible:
            hist_elig_by_day[r.date] = hist_elig_by_day.get(r.date, 0) + int(r.units_dispensed)
            hist_elig_series.setdefault((r.facility_id, r.medicine_id), []).append(
                int(r.units_dispensed)
            )

    hist_raw_mean = (
        round(sum(hist_raw_by_day.values()) / len(hist_raw_by_day), 2) if hist_raw_by_day else None
    )
    hist_elig_mean = (
        round(sum(hist_elig_by_day.values()) / len(hist_elig_by_day), 2)
        if hist_elig_by_day
        else None
    )

    forecast_start = eff_ref + timedelta(days=1)
    forecast_end = eff_ref + timedelta(days=horizon_days)
    limitations = [
        "Operational baseline estimate only (not an AI/ML prediction): projects trailing 28-day eligible PHC dispensing mean across the requested horizon without fabricated confidence claims.",
        RESIDUAL_CENSORING_NOTE,
        "Accuracy is NOT evaluated operationally (accuracy_evaluated=false) because true latent demand on stockout days is unobserved.",
    ]
    if stale_warning:
        limitations.insert(0, stale_warning)

    # Check if requested reference_date has zero trailing observations (stale gap) or <3 eligible
    if latest_daily_date is None or eff_ref > latest_daily_date + timedelta(days=TRAILING_DEMAND_WINDOW_DAYS - 1):
        return ForecastResponse(
            medicine_id=medicine_id,
            medicine_name=med_name,
            facility_id=facility_id,
            facility_name=fac_name,
            status="stale_or_insufficient_data",
            accuracy_evaluated=False,
            latest_daily_date=latest_daily_date,
            requested_reference_date=eff_ref,
            current_calendar_date=current_cal,
            data_staleness_days=staleness_days,
            is_stale_snapshot=True,
            stale_warning=stale_warning or "No recent operational observations within trailing 28-day window.",
            history_days=history_days,
            horizon_days=horizon_days,
            forecast_window_start=forecast_start,
            forecast_window_end=forecast_end,
            eligible_observation_days=0,
            excluded_observation_days=excluded_days,
            excluded_stockout_days=excluded_stockout,
            excluded_recovery_days=excluded_recovery,
            baseline_daily_rate=None,
            projected_total=None,
            uncertainty_lower_total=None,
            uncertainty_upper_total=None,
            residual_censoring_note=RESIDUAL_CENSORING_NOTE,
            limitations=limitations,
            historical_series=historical_series,
            forecast_series=[],
        )

    if not eligible_series_rates:
        return ForecastResponse(
            medicine_id=medicine_id,
            medicine_name=med_name,
            facility_id=facility_id,
            facility_name=fac_name,
            status="insufficient_evidence",
            accuracy_evaluated=False,
            latest_daily_date=latest_daily_date,
            requested_reference_date=eff_ref,
            current_calendar_date=current_cal,
            data_staleness_days=staleness_days,
            is_stale_snapshot=is_stale,
            stale_warning=stale_warning,
            history_days=history_days,
            horizon_days=horizon_days,
            forecast_window_start=forecast_start,
            forecast_window_end=forecast_end,
            eligible_observation_days=len(eligible_day_dates),
            excluded_observation_days=excluded_days,
            excluded_stockout_days=excluded_stockout,
            excluded_recovery_days=excluded_recovery,
            baseline_daily_rate=None,
            projected_total=None,
            uncertainty_lower_total=None,
            uncertainty_upper_total=None,
            residual_censoring_note=RESIDUAL_CENSORING_NOTE,
            limitations=limitations,
            historical_series=historical_series,
            forecast_series=[],
        )

    baseline_daily = round(sum(eligible_series_rates.values()), 2)
    if hist_raw_mean is not None and hist_elig_mean is not None:
        delta_pct = round(((baseline_daily - hist_elig_mean) / hist_elig_mean) * 100.0, 1) if hist_elig_mean > 0 else 0.0
        sign = "+" if delta_pct > 0 else ""
        limitations.append(
            f"Historical comparison ({history_days}d window): unadjusted raw mean was {hist_raw_mean:.1f} units/day vs. "
            f"{hist_elig_mean:.1f} units/day across eligible days ({sign}{delta_pct:.1f}% vs. 28d operational baseline {baseline_daily:.1f}/day)."
        )

    # Weekday adjustment indices only if >= 14 eligible observations exist across scope
    total_obs_count = sum(len(v) for v in weekday_totals.values())
    weekday_mult = {w: 1.0 for w in range(7)}
    if total_obs_count >= 14 and all(len(weekday_totals[w]) >= 1 for w in range(7)):
        raw_mult = {w: sum(weekday_totals[w]) / len(weekday_totals[w]) for w in range(7)}
        mean_m = sum(raw_mult.values()) / 7.0
        if mean_m > 0:
            weekday_mult = {
                w: max(0.5, min(1.8, raw_mult[w] / mean_m)) for w in range(7)
            }

    # Empirical residual spread (when >= 7 scope days observed cleanly)
    per_day_std: float | None = None
    if len(daily_scope_totals) >= 7:
        vals = list(daily_scope_totals.values())
        mu = sum(vals) / len(vals)
        var = sum((x - mu) ** 2 for x in vals) / (len(vals) - 1)
        per_day_std = math.sqrt(var)

    forecast_series: list[ForecastPoint] = []
    proj_total = 0.0
    lower_total = 0.0
    upper_total = 0.0
    has_bounds = per_day_std is not None

    for offset in range(1, horizon_days + 1):
        target_d = eff_ref + timedelta(days=offset)
        pred = round(baseline_daily * weekday_mult[target_d.weekday()], 1)
        proj_total += pred
        if has_bounds and per_day_std is not None:
            margin = 1.28 * per_day_std
            lo = round(max(0.0, pred - margin), 1)
            hi = round(pred + margin, 1)
            lower_total += lo
            upper_total += hi
        else:
            lo = None
            hi = None
        forecast_series.append(
            ForecastPoint(date=target_d, predicted_units=pred, lower_bound=lo, upper_bound=hi)
        )

    return ForecastResponse(
        medicine_id=medicine_id,
        medicine_name=med_name,
        facility_id=facility_id,
        facility_name=fac_name,
        status="baseline_ready",
        accuracy_evaluated=False,
        latest_daily_date=latest_daily_date,
        requested_reference_date=eff_ref,
        current_calendar_date=current_cal,
        data_staleness_days=staleness_days,
        is_stale_snapshot=is_stale,
        stale_warning=stale_warning,
        history_days=history_days,
        horizon_days=horizon_days,
        forecast_window_start=forecast_start,
        forecast_window_end=forecast_end,
        eligible_observation_days=len(eligible_day_dates),
        excluded_observation_days=excluded_days,
        excluded_stockout_days=excluded_stockout,
        excluded_recovery_days=excluded_recovery,
        baseline_daily_rate=baseline_daily,
        projected_total=round(proj_total, 1),
        uncertainty_lower_total=round(lower_total, 1) if has_bounds else None,
        uncertainty_upper_total=round(upper_total, 1) if has_bounds else None,
        residual_censoring_note=RESIDUAL_CENSORING_NOTE,
        limitations=limitations,
        historical_series=historical_series,
        forecast_series=forecast_series,
    )
