"""SQLAlchemy 2.0 ORM models and stock calculation helpers for Stock Sense."""

from collections.abc import Iterable
from datetime import date, datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    select,
)
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship

from app.db.base import Base


def utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class Facility(Base):
    """Healthcare facility (District Depot replenishment hub or PHC)."""

    __tablename__ = "facilities"
    __table_args__ = (
        CheckConstraint("facility_type IN ('district_depot', 'phc')", name="facility_type_valid"),
        Index("ix_facilities_type", "facility_type"),
        Index("ix_facilities_parent", "parent_facility_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    facility_type: Mapped[str] = mapped_column(String(32), nullable=False)
    parent_facility_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("facilities.id", ondelete="RESTRICT"), nullable=True
    )
    region: Mapped[str] = mapped_column(String(80), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    parent_facility: Mapped["Facility | None"] = relationship(
        "Facility", remote_side=[id], back_populates="child_facilities"
    )
    child_facilities: Mapped[list["Facility"]] = relationship(
        "Facility", back_populates="parent_facility"
    )


class Supplier(Base):
    """Upstream medicine supplier with delivery lead-time characteristics."""

    __tablename__ = "suppliers"
    __table_args__ = (
        CheckConstraint("expected_lead_time_days > 0", name="expected_lead_time_positive"),
        CheckConstraint("lead_time_std_days >= 0", name="lead_time_std_non_negative"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    region: Mapped[str] = mapped_column(String(80), nullable=False)
    expected_lead_time_days: Mapped[int] = mapped_column(Integer, nullable=False)
    lead_time_std_days: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    medicines: Mapped[list["Medicine"]] = relationship("Medicine", back_populates="preferred_supplier")


class Medicine(Base):
    """Essential medicine catalog entry with canonical dispensing unit."""

    __tablename__ = "medicines"
    __table_args__ = (
        CheckConstraint("safety_buffer_days > 0", name="safety_buffer_positive"),
        CheckConstraint("target_coverage_days > 0", name="target_coverage_positive"),
        CheckConstraint("expiry_alert_days > 0", name="expiry_alert_positive"),
        Index("ix_medicines_category", "category"),
        Index("ix_medicines_supplier", "preferred_supplier_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    category: Mapped[str] = mapped_column(String(60), nullable=False)
    unit: Mapped[str] = mapped_column(String(32), nullable=False)
    preferred_supplier_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("suppliers.id", ondelete="RESTRICT"), nullable=False
    )
    safety_buffer_days: Mapped[int] = mapped_column(Integer, default=14, nullable=False)
    target_coverage_days: Mapped[int] = mapped_column(Integer, default=28, nullable=False)
    expiry_alert_days: Mapped[int] = mapped_column(Integer, default=60, nullable=False)
    is_essential: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    preferred_supplier: Mapped["Supplier"] = relationship("Supplier", back_populates="medicines")


class InventoryBatch(Base):
    """Batch-level physical stock, reservations, and expiry tracking."""

    __tablename__ = "inventory_batches"
    __table_args__ = (
        UniqueConstraint(
            "facility_id",
            "medicine_id",
            "batch_number",
            name="uq_inventory_batches_fac_med_batch",
        ),
        CheckConstraint("quantity_on_hand >= 0", name="quantity_on_hand_non_negative"),
        CheckConstraint("quantity_reserved >= 0", name="quantity_reserved_non_negative"),
        CheckConstraint("quantity_reserved <= quantity_on_hand", name="reserved_lte_on_hand"),
        CheckConstraint(
            "status IN ('active', 'quarantined', 'expired', 'depleted')",
            name="batch_status_valid",
        ),
        CheckConstraint(
            "status != 'quarantined' OR quarantined_at IS NOT NULL",
            name="quarantined_at_required",
        ),
        Index("ix_batches_fefo", "facility_id", "medicine_id", "expiry_date"),
        Index("ix_batches_expiry", "expiry_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    facility_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("facilities.id", ondelete="RESTRICT"), nullable=False
    )
    medicine_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("medicines.id", ondelete="RESTRICT"), nullable=False
    )
    batch_number: Mapped[str] = mapped_column(String(40), nullable=False)
    quantity_on_hand: Mapped[int] = mapped_column(Integer, nullable=False)
    quantity_reserved: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    expiry_date: Mapped[date] = mapped_column(Date, nullable=False)
    received_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="active", nullable=False)
    quarantined_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    facility: Mapped["Facility"] = relationship("Facility")
    medicine: Mapped["Medicine"] = relationship("Medicine")

    def is_usable_on(self, reference_date: date) -> bool:
        """Return True when the batch is active, received, and unexpired on reference_date."""
        return (
            self.status == "active"
            and self.received_date <= reference_date
            and self.expiry_date > reference_date
        )

    def usable_quantity(self, reference_date: date) -> int:
        """Return usable units (on_hand - reserved) if eligible on reference_date, else 0."""
        if not self.is_usable_on(reference_date):
            return 0
        return max(0, self.quantity_on_hand - self.quantity_reserved)


class DailyConsumption(Base):
    """Daily stock accounting ledger and observed dispensing per facility and medicine."""

    __tablename__ = "daily_consumption"
    __table_args__ = (
        UniqueConstraint("facility_id", "medicine_id", "date", name="uq_daily_consumption_fac_med_date"),
        CheckConstraint("opening_stock >= 0", name="opening_stock_non_negative"),
        CheckConstraint("receipts >= 0", name="receipts_non_negative"),
        CheckConstraint("transfers_in >= 0", name="transfers_in_non_negative"),
        CheckConstraint("adjustment_gains >= 0", name="adjustment_gains_non_negative"),
        CheckConstraint("units_dispensed >= 0", name="units_dispensed_non_negative"),
        CheckConstraint("transfers_out >= 0", name="transfers_out_non_negative"),
        CheckConstraint("adjustment_losses >= 0", name="adjustment_losses_non_negative"),
        CheckConstraint("closing_stock >= 0", name="closing_stock_non_negative"),
        CheckConstraint("usable_closing_stock >= 0", name="usable_closing_stock_non_negative"),
        CheckConstraint("usable_closing_stock <= closing_stock", name="usable_lte_closing_stock"),
        CheckConstraint(
            "opening_stock + receipts + transfers_in + adjustment_gains "
            "- units_dispensed - transfers_out - adjustment_losses = closing_stock",
            name="daily_reconciliation_valid",
        ),
        Index("ix_consumption_series", "facility_id", "medicine_id", "date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    facility_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("facilities.id", ondelete="RESTRICT"), nullable=False
    )
    medicine_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("medicines.id", ondelete="RESTRICT"), nullable=False
    )
    date: Mapped[date] = mapped_column(Date, nullable=False)
    opening_stock: Mapped[int] = mapped_column(Integer, nullable=False)
    receipts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    transfers_in: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    adjustment_gains: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    units_dispensed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    transfers_out: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    adjustment_losses: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    closing_stock: Mapped[int] = mapped_column(Integer, nullable=False)
    usable_closing_stock: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    facility: Mapped["Facility"] = relationship("Facility")
    medicine: Mapped["Medicine"] = relationship("Medicine")


class StockoutEvent(Base):
    """Stockout episodes with cumulative episode-level estimated unmet demand."""

    __tablename__ = "stockout_events"
    __table_args__ = (
        CheckConstraint("stockout_days >= 1", name="stockout_days_positive"),
        CheckConstraint(
            "estimated_unmet_units IS NULL OR estimated_unmet_units >= 0",
            name="unmet_units_non_negative",
        ),
        CheckConstraint("end_date IS NULL OR end_date >= start_date", name="stockout_end_after_start"),
        CheckConstraint(
            "cause IN ('demand_spike', 'supplier_delay', 'expiry_writeoff', 'under_order', 'depot_shortage', 'insufficient_evidence')",
            name="stockout_cause_valid",
        ),
        Index("ix_stockouts_series", "facility_id", "medicine_id", "start_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    facility_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("facilities.id", ondelete="RESTRICT"), nullable=False
    )
    medicine_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("medicines.id", ondelete="RESTRICT"), nullable=False
    )
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    stockout_days: Mapped[int] = mapped_column(Integer, nullable=False)
    estimated_unmet_units: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cause: Mapped[str] = mapped_column(String(32), nullable=False)
    notes: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    facility: Mapped["Facility"] = relationship("Facility")
    medicine: Mapped["Medicine"] = relationship("Medicine")


class PurchaseOrder(Base):
    """Single-medicine supplier purchase orders and delivery tracking."""

    __tablename__ = "purchase_orders"
    __table_args__ = (
        CheckConstraint("quantity_ordered > 0", name="po_quantity_ordered_positive"),
        CheckConstraint(
            "quantity_delivered IS NULL OR quantity_delivered >= 0",
            name="po_quantity_delivered_non_negative",
        ),
        CheckConstraint("expected_delivery_date >= ordered_date", name="po_expected_after_ordered"),
        CheckConstraint(
            "status IN ('ordered', 'in_transit', 'delayed', 'delivered', 'cancelled')",
            name="po_status_valid",
        ),
        Index("ix_po_facility_med_status", "facility_id", "medicine_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_number: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    facility_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("facilities.id", ondelete="RESTRICT"), nullable=False
    )
    medicine_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("medicines.id", ondelete="RESTRICT"), nullable=False
    )
    supplier_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("suppliers.id", ondelete="RESTRICT"), nullable=False
    )
    received_batch_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("inventory_batches.id", ondelete="SET NULL"), nullable=True
    )
    ordered_date: Mapped[date] = mapped_column(Date, nullable=False)
    expected_delivery_date: Mapped[date] = mapped_column(Date, nullable=False)
    actual_delivery_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    quantity_ordered: Mapped[int] = mapped_column(Integer, nullable=False)
    quantity_delivered: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="ordered", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    facility: Mapped["Facility"] = relationship("Facility")
    medicine: Mapped["Medicine"] = relationship("Medicine")
    supplier: Mapped["Supplier"] = relationship("Supplier")
    received_batch: Mapped["InventoryBatch | None"] = relationship("InventoryBatch")


class StockTransfer(Base):
    """Authorised inter-facility medicine redistribution lifecycle."""

    __tablename__ = "stock_transfers"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="transfer_quantity_positive"),
        CheckConstraint("source_facility_id != target_facility_id", name="transfer_distinct_facilities"),
        CheckConstraint(
            "status IN ('recommended', 'authorised', 'in_transit', 'completed', 'rejected')",
            name="transfer_status_valid",
        ),
        Index("ix_transfers_status", "status", "target_facility_id"),
        Index("ix_transfers_request_group", "request_group_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_facility_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("facilities.id", ondelete="RESTRICT"), nullable=False
    )
    target_facility_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("facilities.id", ondelete="RESTRICT"), nullable=False
    )
    medicine_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("medicines.id", ondelete="RESTRICT"), nullable=False
    )
    source_batch_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("inventory_batches.id", ondelete="SET NULL"), nullable=True
    )
    destination_batch_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("inventory_batches.id", ondelete="SET NULL"), nullable=True
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="recommended", nullable=False)
    request_group_id: Mapped[str | None] = mapped_column(String(48), nullable=True)
    authorised_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    authorised_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    source_facility: Mapped["Facility"] = relationship("Facility", foreign_keys=[source_facility_id])
    target_facility: Mapped["Facility"] = relationship("Facility", foreign_keys=[target_facility_id])
    medicine: Mapped["Medicine"] = relationship("Medicine")
    source_batch: Mapped["InventoryBatch | None"] = relationship(
        "InventoryBatch", foreign_keys=[source_batch_id]
    )
    destination_batch: Mapped["InventoryBatch | None"] = relationship(
        "InventoryBatch", foreign_keys=[destination_batch_id]
    )


class ProcurementDraftItem(Base):
    """Human-reviewed procurement and redistribution draft recommendations."""

    __tablename__ = "procurement_draft_items"
    __table_args__ = (
        CheckConstraint(
            "action_type IN ('purchase', 'redistribution')",
            name="draft_action_type_valid",
        ),
        CheckConstraint("recommended_units >= 0", name="draft_recommended_non_negative"),
        CheckConstraint("draft_units >= 1 AND draft_units <= 999999", name="draft_units_range"),
        CheckConstraint(
            "status IN ('draft', 'submitted', 'discarded')",
            name="draft_status_valid",
        ),
        Index("ix_draft_status_med", "status", "medicine_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    facility_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("facilities.id", ondelete="RESTRICT"), nullable=False
    )
    medicine_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("medicines.id", ondelete="RESTRICT"), nullable=False
    )
    source_facility_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("facilities.id", ondelete="RESTRICT"), nullable=True
    )
    action_type: Mapped[str] = mapped_column(String(24), default="purchase", nullable=False)
    recommended_units: Mapped[int] = mapped_column(Integer, nullable=False)
    draft_units: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="draft", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    facility: Mapped["Facility"] = relationship("Facility", foreign_keys=[facility_id])
    medicine: Mapped["Medicine"] = relationship("Medicine")
    source_facility: Mapped["Facility | None"] = relationship(
        "Facility", foreign_keys=[source_facility_id]
    )


class ActivityLog(Base):
    """Audit trail for stock receipts, batch reviews, and authorised actions."""

    __tablename__ = "activity_logs"
    __table_args__ = (Index("ix_activity_created", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    detail: Mapped[str] = mapped_column(String(255), nullable=False)
    facility_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("facilities.id", ondelete="SET NULL"), nullable=True
    )
    medicine_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("medicines.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    facility: Mapped["Facility | None"] = relationship("Facility")
    medicine: Mapped["Medicine | None"] = relationship("Medicine")


class InventoryTransaction(Base):
    """Operational inventory receipt/adjustment ledger without mutating historical daily rows."""

    __tablename__ = "inventory_transactions"
    __table_args__ = (
        CheckConstraint(
            "transaction_type IN ('receipt', 'adjustment_gain', 'adjustment_loss', 'transfer_in', 'transfer_out')",
            name="inv_tx_type_valid",
        ),
        CheckConstraint("quantity > 0", name="inv_tx_quantity_positive"),
        CheckConstraint("batch_quantity_before >= 0", name="inv_tx_before_non_negative"),
        CheckConstraint("batch_quantity_after >= 0", name="inv_tx_after_non_negative"),
        Index("ix_inv_tx_fac_med_date", "facility_id", "medicine_id", "transaction_date"),
        Index("ix_inv_tx_batch", "batch_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    facility_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("facilities.id", ondelete="RESTRICT"), nullable=False
    )
    medicine_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("medicines.id", ondelete="RESTRICT"), nullable=False
    )
    batch_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("inventory_batches.id", ondelete="RESTRICT"), nullable=False
    )
    transaction_type: Mapped[str] = mapped_column(String(24), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    batch_quantity_before: Mapped[int] = mapped_column(Integer, nullable=False)
    batch_quantity_after: Mapped[int] = mapped_column(Integer, nullable=False)
    transaction_date: Mapped[date] = mapped_column(Date, nullable=False)
    reference_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    notes: Mapped[str | None] = mapped_column(String(255), nullable=True)
    recorded_by: Mapped[str] = mapped_column(String(80), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    facility: Mapped["Facility"] = relationship("Facility")
    medicine: Mapped["Medicine"] = relationship("Medicine")
    batch: Mapped["InventoryBatch"] = relationship("InventoryBatch")


def calculate_physical_stock(
    batches: Iterable[InventoryBatch],
    *,
    facility_id: str,
    medicine_id: str,
    reference_date: date,
) -> int:
    """Compute physical stock held at (facility_id, medicine_id) as of reference_date.

    Includes active, quarantined, and un-disposed expired batches already received
    on or before reference_date (all physical quantity_on_hand).
    """
    return sum(
        batch.quantity_on_hand
        for batch in batches
        if batch.facility_id == facility_id
        and batch.medicine_id == medicine_id
        and batch.received_date <= reference_date
    )


def calculate_usable_stock(
    batches: Iterable[InventoryBatch],
    *,
    facility_id: str,
    medicine_id: str,
    reference_date: date,
) -> int:
    """Compute usable stock at (facility_id, medicine_id) as of reference_date.

    Includes only active, received, unexpired batches minus reserved units.
    Excludes quarantined, expired, depleted, and reserved quantities.
    """
    return sum(
        batch.usable_quantity(reference_date)
        for batch in batches
        if batch.facility_id == facility_id and batch.medicine_id == medicine_id
    )


def query_physical_stock(
    session: Session,
    *,
    facility_id: str,
    medicine_id: str,
    reference_date: date,
) -> int:
    """Query total physical stock (including quarantined/un-disposed) from SQLite."""
    stmt = select(func.coalesce(func.sum(InventoryBatch.quantity_on_hand), 0)).where(
        InventoryBatch.facility_id == facility_id,
        InventoryBatch.medicine_id == medicine_id,
        InventoryBatch.received_date <= reference_date,
    )
    return int(session.scalar(stmt) or 0)


def query_usable_stock(
    session: Session,
    *,
    facility_id: str,
    medicine_id: str,
    reference_date: date,
) -> int:
    """Query total usable stock (active, unexpired, unquarantined, net of reserved)."""
    net_expr = InventoryBatch.quantity_on_hand - InventoryBatch.quantity_reserved
    stmt = select(func.coalesce(func.sum(net_expr), 0)).where(
        InventoryBatch.facility_id == facility_id,
        InventoryBatch.medicine_id == medicine_id,
        InventoryBatch.status == "active",
        InventoryBatch.received_date <= reference_date,
        InventoryBatch.expiry_date > reference_date,
    )
    return int(session.scalar(stmt) or 0)
