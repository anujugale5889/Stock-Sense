"""Operational batch expiry classification, FEFO ranking, and human review service."""

from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import ActivityLog, Facility, InventoryBatch, Medicine
from app.schemas.expiry import (
    ExpiryBatchItem,
    ExpiryCohort,
    ExpiryIntelligenceResponse,
    ExpirySummaryBucket,
    ReviewBatchRequest,
    ReviewBatchResponse,
)
from app.services.stock_metrics import ApiDomainError


def _classify_batch(b: InventoryBatch, reference_date: date) -> tuple[ExpiryCohort, int | None]:
    if b.expiry_date is None:
        return "missing_expiry", None
    days_left = (b.expiry_date - reference_date).days
    if b.status == "quarantined" and (b.quarantined_at is None or b.quarantined_at <= reference_date):
        return "quarantined", days_left
    if b.status == "expired" or days_left <= 0:
        return "expired", days_left
    if days_left <= 30:
        return "expiring_30d", days_left
    if days_left <= 60:
        return "expiring_60d", days_left
    if days_left <= 90:
        return "expiring_90d", days_left
    return "healthy", days_left


def get_expiry_intelligence(
    db: Session,
    *,
    reference_date: date,
    window_days: int | None = 90,
    facility_id: str | None = None,
    medicine_id: str | None = None,
    include_quarantined: bool = True,
    include_expired: bool = True,
    reviewed: bool | None = None,
    limit: int = 100,
    offset: int = 0,
) -> ExpiryIntelligenceResponse:
    """Return FEFO-ranked batch expiry watchlist and facility/medicine cohort summaries."""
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

    all_batches = db.scalars(
        select(InventoryBatch)
        .where(
            InventoryBatch.received_date <= reference_date,
            InventoryBatch.status != "depleted",
        )
        .order_by(
            InventoryBatch.expiry_date.asc(),
            InventoryBatch.received_date.asc(),
            InventoryBatch.id.asc(),
        )
    ).all()

    # Prioritise dispensable FEFO batches first (usable > 0 sorted earliest expiry first),
    # followed by expired/quarantined/zero-usable lots requiring containment review.
    relevant = sorted(
        [b for b in all_batches if b.quantity_on_hand > 0 or b.status == "expired"],
        key=lambda b: (
            0 if b.usable_quantity(reference_date) > 0 else 1,
            b.expiry_date if b.expiry_date is not None else date.max,
            -b.usable_quantity(reference_date),
            b.received_date,
            b.id,
        ),
    )

    expired_count = 0
    exp30_count = 0
    exp60_count = 0
    exp90_count = 0
    quar_count = 0
    reviewed_count = 0

    fac_buckets: dict[str, dict[str, int]] = {}
    med_buckets: dict[str, dict[str, int]] = {}
    ranked_items: list[ExpiryBatchItem] = []

    for rank_idx, b in enumerate(relevant, start=1):
        cohort, days_left = _classify_batch(b, reference_date)
        if cohort == "expired":
            expired_count += 1
        elif cohort == "expiring_30d":
            exp30_count += 1
        elif cohort == "expiring_60d":
            exp60_count += 1
        elif cohort == "expiring_90d":
            exp90_count += 1
        elif cohort == "quarantined":
            quar_count += 1
        if b.reviewed_at is not None:
            reviewed_count += 1

        fb = fac_buckets.setdefault(
            b.facility_id,
            {"exp": 0, "e30": 0, "e60": 0, "quar": 0, "rev": 0, "unrev_risk": 0},
        )
        mb = med_buckets.setdefault(
            b.medicine_id,
            {"exp": 0, "e30": 0, "e60": 0, "quar": 0, "rev": 0, "unrev_risk": 0},
        )
        for bucket in (fb, mb):
            if cohort == "expired":
                bucket["exp"] += b.quantity_on_hand
            elif cohort == "expiring_30d":
                bucket["e30"] += b.quantity_on_hand
            elif cohort == "expiring_60d":
                bucket["e60"] += b.quantity_on_hand
            elif cohort == "quarantined":
                bucket["quar"] += b.quantity_on_hand
            if b.reviewed_at is not None:
                bucket["rev"] += 1
            elif cohort in ("expired", "expiring_30d", "expiring_60d", "quarantined"):
                bucket["unrev_risk"] += 1

        if facility_id is not None and b.facility_id != facility_id:
            continue
        if medicine_id is not None and b.medicine_id != medicine_id:
            continue
        if not include_quarantined and cohort == "quarantined":
            continue
        if not include_expired and cohort == "expired":
            continue
        if reviewed is True and b.reviewed_at is None:
            continue
        if reviewed is False and b.reviewed_at is not None:
            continue
        if window_days is not None and cohort not in ("quarantined", "expired", "missing_expiry"):
            if days_left is None or days_left > window_days:
                continue

        ranked_items.append(
            ExpiryBatchItem(
                id=b.id,
                facility_id=b.facility_id,
                facility_code=fac_map[b.facility_id].code,
                facility_name=fac_map[b.facility_id].name,
                medicine_id=b.medicine_id,
                medicine_name=med_map[b.medicine_id].name,
                batch_number=b.batch_number,
                quantity_on_hand=b.quantity_on_hand,
                quantity_reserved=b.quantity_reserved,
                usable_quantity=b.usable_quantity(reference_date),
                expiry_date=b.expiry_date,
                received_date=b.received_date,
                days_until_expiry=days_left,
                status=b.status,
                cohort=cohort,
                quarantined_at=b.quarantined_at,
                reviewed_at=b.reviewed_at,
                fefo_priority_rank=rank_idx,
            )
        )

    by_facility = [
        ExpirySummaryBucket(
            key_id=fid,
            label=fac_map[fid].name,
            expired_units=vals["exp"],
            expiring_30d_units=vals["e30"],
            expiring_60d_units=vals["e60"],
            quarantined_units=vals["quar"],
            reviewed_batches=vals["rev"],
            unreviewed_at_risk_batches=vals["unrev_risk"],
        )
        for fid, vals in sorted(fac_buckets.items())
    ]
    by_medicine = [
        ExpirySummaryBucket(
            key_id=mid,
            label=med_map[mid].name,
            expired_units=vals["exp"],
            expiring_30d_units=vals["e30"],
            expiring_60d_units=vals["e60"],
            quarantined_units=vals["quar"],
            reviewed_batches=vals["rev"],
            unreviewed_at_risk_batches=vals["unrev_risk"],
        )
        for mid, vals in sorted(med_buckets.items())
    ]

    total = len(ranked_items)
    sliced = ranked_items[offset : offset + limit]
    return ExpiryIntelligenceResponse(
        reference_date=reference_date,
        window_days=window_days,
        expired_batches_count=expired_count,
        expiring_30d_count=exp30_count,
        expiring_60d_count=exp60_count,
        expiring_90d_count=exp90_count,
        quarantined_count=quar_count,
        reviewed_count=reviewed_count,
        by_facility=by_facility,
        by_medicine=by_medicine,
        total=total,
        limit=limit,
        offset=offset,
        items=sliced,
    )


def review_expiry_batch(
    db: Session,
    *,
    batch_id: int,
    payload: ReviewBatchRequest,
    reference_date: date,
) -> ReviewBatchResponse:
    """Mark an operational batch reviewed without altering stock quantities."""
    batch = db.get(InventoryBatch, batch_id)
    if batch is None:
        raise ApiDomainError(
            status_code=404,
            code="batch_not_found",
            message=f"InventoryBatch id={batch_id} was not found.",
        )

    now_ts = datetime.now(timezone.utc)
    batch.reviewed_at = now_ts
    batch.updated_at = now_ts

    fac = db.get(Facility, batch.facility_id)
    med = db.get(Medicine, batch.medicine_id)
    assert fac is not None and med is not None

    detail_extra = f" · {payload.notes}" if payload.notes else ""
    db.add(
        ActivityLog(
            event_type="batch_reviewed",
            title="Batch reviewed",
            detail=f"{batch.batch_number} · {med.name} by {payload.reviewed_by}{detail_extra}"[:255],
            facility_id=batch.facility_id,
            medicine_id=batch.medicine_id,
            created_at=now_ts,
        )
    )
    db.commit()
    db.refresh(batch)

    cohort, days_left = _classify_batch(batch, reference_date)
    return ReviewBatchResponse(
        batch=ExpiryBatchItem(
            id=batch.id,
            facility_id=batch.facility_id,
            facility_code=fac.code,
            facility_name=fac.name,
            medicine_id=batch.medicine_id,
            medicine_name=med.name,
            batch_number=batch.batch_number,
            quantity_on_hand=batch.quantity_on_hand,
            quantity_reserved=batch.quantity_reserved,
            usable_quantity=batch.usable_quantity(reference_date),
            expiry_date=batch.expiry_date,
            received_date=batch.received_date,
            days_until_expiry=days_left,
            status=batch.status,
            cohort=cohort,
            quarantined_at=batch.quarantined_at,
            reviewed_at=batch.reviewed_at,
            fefo_priority_rank=1,
        ),
        message=f"Batch {batch.batch_number} marked reviewed; stock quantities unchanged.",
    )
