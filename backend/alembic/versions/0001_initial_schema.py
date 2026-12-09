"""Initial 10-table Stock Sense operational schema.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-08
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0001_initial_schema"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create all 10 operational tables, constraints, and indexes."""
    op.create_table(
        "facilities",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("facility_type", sa.String(length=32), nullable=False),
        sa.Column("parent_facility_id", sa.String(length=32), nullable=True),
        sa.Column("region", sa.String(length=80), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "facility_type IN ('district_depot', 'phc')",
            name=op.f("ck_facilities_facility_type_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["parent_facility_id"],
            ["facilities.id"],
            name=op.f("fk_facilities_parent_facility_id_facilities"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_facilities")),
        sa.UniqueConstraint("code", name=op.f("uq_facilities_code")),
    )
    op.create_index("ix_facilities_parent", "facilities", ["parent_facility_id"], unique=False)
    op.create_index("ix_facilities_type", "facilities", ["facility_type"], unique=False)

    op.create_table(
        "suppliers",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("region", sa.String(length=80), nullable=False),
        sa.Column("expected_lead_time_days", sa.Integer(), nullable=False),
        sa.Column("lead_time_std_days", sa.Float(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "expected_lead_time_days > 0",
            name=op.f("ck_suppliers_expected_lead_time_positive"),
        ),
        sa.CheckConstraint(
            "lead_time_std_days >= 0",
            name=op.f("ck_suppliers_lead_time_std_non_negative"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_suppliers")),
        sa.UniqueConstraint("code", name=op.f("uq_suppliers_code")),
    )

    op.create_table(
        "medicines",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("category", sa.String(length=60), nullable=False),
        sa.Column("unit", sa.String(length=32), nullable=False),
        sa.Column("preferred_supplier_id", sa.String(length=32), nullable=False),
        sa.Column("safety_buffer_days", sa.Integer(), nullable=False),
        sa.Column("target_coverage_days", sa.Integer(), nullable=False),
        sa.Column("expiry_alert_days", sa.Integer(), nullable=False),
        sa.Column("is_essential", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "expiry_alert_days > 0",
            name=op.f("ck_medicines_expiry_alert_positive"),
        ),
        sa.CheckConstraint(
            "safety_buffer_days > 0",
            name=op.f("ck_medicines_safety_buffer_positive"),
        ),
        sa.CheckConstraint(
            "target_coverage_days > 0",
            name=op.f("ck_medicines_target_coverage_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["preferred_supplier_id"],
            ["suppliers.id"],
            name=op.f("fk_medicines_preferred_supplier_id_suppliers"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_medicines")),
        sa.UniqueConstraint("name", name=op.f("uq_medicines_name")),
    )
    op.create_index("ix_medicines_category", "medicines", ["category"], unique=False)
    op.create_index("ix_medicines_supplier", "medicines", ["preferred_supplier_id"], unique=False)

    op.create_table(
        "inventory_batches",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("facility_id", sa.String(length=32), nullable=False),
        sa.Column("medicine_id", sa.String(length=32), nullable=False),
        sa.Column("batch_number", sa.String(length=40), nullable=False),
        sa.Column("quantity_on_hand", sa.Integer(), nullable=False),
        sa.Column("quantity_reserved", sa.Integer(), nullable=False),
        sa.Column("expiry_date", sa.Date(), nullable=False),
        sa.Column("received_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('active', 'quarantined', 'expired', 'depleted')",
            name=op.f("ck_inventory_batches_batch_status_valid"),
        ),
        sa.CheckConstraint(
            "quantity_on_hand >= 0",
            name=op.f("ck_inventory_batches_quantity_on_hand_non_negative"),
        ),
        sa.CheckConstraint(
            "quantity_reserved >= 0",
            name=op.f("ck_inventory_batches_quantity_reserved_non_negative"),
        ),
        sa.CheckConstraint(
            "quantity_reserved <= quantity_on_hand",
            name=op.f("ck_inventory_batches_reserved_lte_on_hand"),
        ),
        sa.ForeignKeyConstraint(
            ["facility_id"],
            ["facilities.id"],
            name=op.f("fk_inventory_batches_facility_id_facilities"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["medicine_id"],
            ["medicines.id"],
            name=op.f("fk_inventory_batches_medicine_id_medicines"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inventory_batches")),
        sa.UniqueConstraint(
            "facility_id",
            "medicine_id",
            "batch_number",
            name="uq_inventory_batches_fac_med_batch",
        ),
    )
    op.create_index("ix_batches_expiry", "inventory_batches", ["expiry_date"], unique=False)
    op.create_index(
        "ix_batches_fefo",
        "inventory_batches",
        ["facility_id", "medicine_id", "expiry_date"],
        unique=False,
    )

    op.create_table(
        "daily_consumption",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("facility_id", sa.String(length=32), nullable=False),
        sa.Column("medicine_id", sa.String(length=32), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("opening_stock", sa.Integer(), nullable=False),
        sa.Column("receipts", sa.Integer(), nullable=False),
        sa.Column("transfers_in", sa.Integer(), nullable=False),
        sa.Column("adjustment_gains", sa.Integer(), nullable=False),
        sa.Column("units_dispensed", sa.Integer(), nullable=False),
        sa.Column("transfers_out", sa.Integer(), nullable=False),
        sa.Column("adjustment_losses", sa.Integer(), nullable=False),
        sa.Column("closing_stock", sa.Integer(), nullable=False),
        sa.Column("is_synthetic", sa.Boolean(), nullable=False),
        sa.CheckConstraint(
            "adjustment_gains >= 0",
            name=op.f("ck_daily_consumption_adjustment_gains_non_negative"),
        ),
        sa.CheckConstraint(
            "adjustment_losses >= 0",
            name=op.f("ck_daily_consumption_adjustment_losses_non_negative"),
        ),
        sa.CheckConstraint(
            "closing_stock >= 0",
            name=op.f("ck_daily_consumption_closing_stock_non_negative"),
        ),
        sa.CheckConstraint(
            "opening_stock + receipts + transfers_in + adjustment_gains "
            "- units_dispensed - transfers_out - adjustment_losses = closing_stock",
            name=op.f("ck_daily_consumption_daily_reconciliation_valid"),
        ),
        sa.CheckConstraint(
            "opening_stock >= 0",
            name=op.f("ck_daily_consumption_opening_stock_non_negative"),
        ),
        sa.CheckConstraint(
            "receipts >= 0",
            name=op.f("ck_daily_consumption_receipts_non_negative"),
        ),
        sa.CheckConstraint(
            "transfers_in >= 0",
            name=op.f("ck_daily_consumption_transfers_in_non_negative"),
        ),
        sa.CheckConstraint(
            "transfers_out >= 0",
            name=op.f("ck_daily_consumption_transfers_out_non_negative"),
        ),
        sa.CheckConstraint(
            "units_dispensed >= 0",
            name=op.f("ck_daily_consumption_units_dispensed_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["facility_id"],
            ["facilities.id"],
            name=op.f("fk_daily_consumption_facility_id_facilities"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["medicine_id"],
            ["medicines.id"],
            name=op.f("fk_daily_consumption_medicine_id_medicines"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_daily_consumption")),
        sa.UniqueConstraint(
            "facility_id",
            "medicine_id",
            "date",
            name="uq_daily_consumption_fac_med_date",
        ),
    )
    op.create_index(
        "ix_consumption_series",
        "daily_consumption",
        ["facility_id", "medicine_id", "date"],
        unique=False,
    )

    op.create_table(
        "stockout_events",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("facility_id", sa.String(length=32), nullable=False),
        sa.Column("medicine_id", sa.String(length=32), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=True),
        sa.Column("stockout_days", sa.Integer(), nullable=False),
        sa.Column("estimated_unmet_units", sa.Integer(), nullable=True),
        sa.Column("cause", sa.String(length=32), nullable=False),
        sa.Column("notes", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "cause IN ('demand_spike', 'supplier_delay', 'expiry_writeoff', 'under_order', 'depot_shortage')",
            name=op.f("ck_stockout_events_stockout_cause_valid"),
        ),
        sa.CheckConstraint(
            "stockout_days >= 1",
            name=op.f("ck_stockout_events_stockout_days_positive"),
        ),
        sa.CheckConstraint(
            "end_date IS NULL OR end_date >= start_date",
            name=op.f("ck_stockout_events_stockout_end_after_start"),
        ),
        sa.CheckConstraint(
            "estimated_unmet_units IS NULL OR estimated_unmet_units >= 0",
            name=op.f("ck_stockout_events_unmet_units_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["facility_id"],
            ["facilities.id"],
            name=op.f("fk_stockout_events_facility_id_facilities"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["medicine_id"],
            ["medicines.id"],
            name=op.f("fk_stockout_events_medicine_id_medicines"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stockout_events")),
    )
    op.create_index(
        "ix_stockouts_series",
        "stockout_events",
        ["facility_id", "medicine_id", "start_date"],
        unique=False,
    )

    op.create_table(
        "purchase_orders",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("order_number", sa.String(length=40), nullable=False),
        sa.Column("facility_id", sa.String(length=32), nullable=False),
        sa.Column("medicine_id", sa.String(length=32), nullable=False),
        sa.Column("supplier_id", sa.String(length=32), nullable=False),
        sa.Column("received_batch_id", sa.Integer(), nullable=True),
        sa.Column("ordered_date", sa.Date(), nullable=False),
        sa.Column("expected_delivery_date", sa.Date(), nullable=False),
        sa.Column("actual_delivery_date", sa.Date(), nullable=True),
        sa.Column("quantity_ordered", sa.Integer(), nullable=False),
        sa.Column("quantity_delivered", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "expected_delivery_date >= ordered_date",
            name=op.f("ck_purchase_orders_po_expected_after_ordered"),
        ),
        sa.CheckConstraint(
            "quantity_delivered IS NULL OR quantity_delivered >= 0",
            name=op.f("ck_purchase_orders_po_quantity_delivered_non_negative"),
        ),
        sa.CheckConstraint(
            "quantity_ordered > 0",
            name=op.f("ck_purchase_orders_po_quantity_ordered_positive"),
        ),
        sa.CheckConstraint(
            "status IN ('ordered', 'in_transit', 'delayed', 'delivered', 'cancelled')",
            name=op.f("ck_purchase_orders_po_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["facility_id"],
            ["facilities.id"],
            name=op.f("fk_purchase_orders_facility_id_facilities"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["medicine_id"],
            ["medicines.id"],
            name=op.f("fk_purchase_orders_medicine_id_medicines"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["received_batch_id"],
            ["inventory_batches.id"],
            name=op.f("fk_purchase_orders_received_batch_id_inventory_batches"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["supplier_id"],
            ["suppliers.id"],
            name=op.f("fk_purchase_orders_supplier_id_suppliers"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_purchase_orders")),
        sa.UniqueConstraint("order_number", name=op.f("uq_purchase_orders_order_number")),
    )
    op.create_index(
        "ix_po_facility_med_status",
        "purchase_orders",
        ["facility_id", "medicine_id", "status"],
        unique=False,
    )

    op.create_table(
        "stock_transfers",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("source_facility_id", sa.String(length=32), nullable=False),
        sa.Column("target_facility_id", sa.String(length=32), nullable=False),
        sa.Column("medicine_id", sa.String(length=32), nullable=False),
        sa.Column("source_batch_id", sa.Integer(), nullable=True),
        sa.Column("destination_batch_id", sa.Integer(), nullable=True),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("authorised_by", sa.String(length=80), nullable=True),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("authorised_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dispatched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "source_facility_id != target_facility_id",
            name=op.f("ck_stock_transfers_transfer_distinct_facilities"),
        ),
        sa.CheckConstraint(
            "quantity > 0",
            name=op.f("ck_stock_transfers_transfer_quantity_positive"),
        ),
        sa.CheckConstraint(
            "status IN ('recommended', 'authorised', 'in_transit', 'completed', 'rejected')",
            name=op.f("ck_stock_transfers_transfer_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["destination_batch_id"],
            ["inventory_batches.id"],
            name=op.f("fk_stock_transfers_destination_batch_id_inventory_batches"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["medicine_id"],
            ["medicines.id"],
            name=op.f("fk_stock_transfers_medicine_id_medicines"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["source_batch_id"],
            ["inventory_batches.id"],
            name=op.f("fk_stock_transfers_source_batch_id_inventory_batches"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["source_facility_id"],
            ["facilities.id"],
            name=op.f("fk_stock_transfers_source_facility_id_facilities"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["target_facility_id"],
            ["facilities.id"],
            name=op.f("fk_stock_transfers_target_facility_id_facilities"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stock_transfers")),
    )
    op.create_index(
        "ix_transfers_status",
        "stock_transfers",
        ["status", "target_facility_id"],
        unique=False,
    )

    op.create_table(
        "procurement_draft_items",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("facility_id", sa.String(length=32), nullable=False),
        sa.Column("medicine_id", sa.String(length=32), nullable=False),
        sa.Column("source_facility_id", sa.String(length=32), nullable=True),
        sa.Column("action_type", sa.String(length=24), nullable=False),
        sa.Column("recommended_units", sa.Integer(), nullable=False),
        sa.Column("draft_units", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "action_type IN ('purchase', 'redistribution')",
            name=op.f("ck_procurement_draft_items_draft_action_type_valid"),
        ),
        sa.CheckConstraint(
            "recommended_units >= 0",
            name=op.f("ck_procurement_draft_items_draft_recommended_non_negative"),
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'submitted', 'discarded')",
            name=op.f("ck_procurement_draft_items_draft_status_valid"),
        ),
        sa.CheckConstraint(
            "draft_units >= 1 AND draft_units <= 999999",
            name=op.f("ck_procurement_draft_items_draft_units_range"),
        ),
        sa.ForeignKeyConstraint(
            ["facility_id"],
            ["facilities.id"],
            name=op.f("fk_procurement_draft_items_facility_id_facilities"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["medicine_id"],
            ["medicines.id"],
            name=op.f("fk_procurement_draft_items_medicine_id_medicines"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["source_facility_id"],
            ["facilities.id"],
            name=op.f("fk_procurement_draft_items_source_facility_id_facilities"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_procurement_draft_items")),
    )
    op.create_index(
        "ix_draft_status_med",
        "procurement_draft_items",
        ["status", "medicine_id"],
        unique=False,
    )

    op.create_table(
        "activity_logs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("event_type", sa.String(length=40), nullable=False),
        sa.Column("title", sa.String(length=120), nullable=False),
        sa.Column("detail", sa.String(length=255), nullable=False),
        sa.Column("facility_id", sa.String(length=32), nullable=True),
        sa.Column("medicine_id", sa.String(length=32), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["facility_id"],
            ["facilities.id"],
            name=op.f("fk_activity_logs_facility_id_facilities"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["medicine_id"],
            ["medicines.id"],
            name=op.f("fk_activity_logs_medicine_id_medicines"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_activity_logs")),
    )
    op.create_index("ix_activity_created", "activity_logs", ["created_at"], unique=False)


def downgrade() -> None:
    """Drop all 10 operational tables in reverse dependency order."""
    op.drop_index("ix_activity_created", table_name="activity_logs")
    op.drop_table("activity_logs")

    op.drop_index("ix_draft_status_med", table_name="procurement_draft_items")
    op.drop_table("procurement_draft_items")

    op.drop_index("ix_transfers_status", table_name="stock_transfers")
    op.drop_table("stock_transfers")

    op.drop_index("ix_po_facility_med_status", table_name="purchase_orders")
    op.drop_table("purchase_orders")

    op.drop_index("ix_stockouts_series", table_name="stockout_events")
    op.drop_table("stockout_events")

    op.drop_index("ix_consumption_series", table_name="daily_consumption")
    op.drop_table("daily_consumption")

    op.drop_index("ix_batches_fefo", table_name="inventory_batches")
    op.drop_index("ix_batches_expiry", table_name="inventory_batches")
    op.drop_table("inventory_batches")

    op.drop_index("ix_medicines_supplier", table_name="medicines")
    op.drop_index("ix_medicines_category", table_name="medicines")
    op.drop_table("medicines")

    op.drop_table("suppliers")

    op.drop_index("ix_facilities_type", table_name="facilities")
    op.drop_index("ix_facilities_parent", table_name="facilities")
    op.drop_table("facilities")
