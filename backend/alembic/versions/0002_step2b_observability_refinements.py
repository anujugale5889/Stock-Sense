"""Step 2B observability refinements: insufficient_evidence cause, usable_closing_stock, quarantined_at, request_group_id.

Revision ID: 0002_step2b_observability_refinements
Revises: 0001_initial_schema
Create Date: 2026-12-08
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0002_step2b_observability_refinements"
down_revision: Union[str, Sequence[str], None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OLD_CAUSE_CHECK = (
    "cause IN ('demand_spike', 'supplier_delay', 'expiry_writeoff', 'under_order', 'depot_shortage')"
)
NEW_CAUSE_CHECK = (
    "cause IN ('demand_spike', 'supplier_delay', 'expiry_writeoff', "
    "'under_order', 'depot_shortage', 'insufficient_evidence')"
)


def upgrade() -> None:
    """Apply Step 2B schema refinements safely after verifying 0001 preconditions."""
    bind = op.get_bind()
    daily_count = bind.execute(sa.text("SELECT COUNT(*) FROM daily_consumption")).scalar_one()
    if daily_count > 0:
        raise RuntimeError(
            f"Migration 0002 aborted: daily_consumption contains {daily_count} historical row(s). "
            "Historical usable_closing_stock cannot be inferred safely without a point-in-time backfill."
        )

    quarantined_count = bind.execute(
        sa.text("SELECT COUNT(*) FROM inventory_batches WHERE status = 'quarantined'")
    ).scalar_one()
    if quarantined_count > 0:
        raise RuntimeError(
            f"Migration 0002 aborted: inventory_batches contains {quarantined_count} row(s) with "
            "status='quarantined'. quarantined_at cannot be inferred safely from 0001 without a backfill."
        )

    with op.batch_alter_table("stockout_events", recreate="always") as batch_op:
        batch_op.drop_constraint(
            op.f("ck_stockout_events_stockout_cause_valid"),
            type_="check",
        )
        batch_op.create_check_constraint(
            op.f("ck_stockout_events_stockout_cause_valid"),
            NEW_CAUSE_CHECK,
        )

    with op.batch_alter_table("daily_consumption", recreate="always") as batch_op:
        batch_op.add_column(
            sa.Column("usable_closing_stock", sa.Integer(), nullable=False, server_default="0")
        )
        batch_op.alter_column("usable_closing_stock", server_default=None)
        batch_op.create_check_constraint(
            op.f("ck_daily_consumption_usable_closing_stock_non_negative"),
            "usable_closing_stock >= 0",
        )
        batch_op.create_check_constraint(
            op.f("ck_daily_consumption_usable_lte_closing_stock"),
            "usable_closing_stock <= closing_stock",
        )

    with op.batch_alter_table("inventory_batches", recreate="always") as batch_op:
        batch_op.add_column(sa.Column("quarantined_at", sa.Date(), nullable=True))
        batch_op.create_check_constraint(
            op.f("ck_inventory_batches_quarantined_at_required"),
            "status != 'quarantined' OR quarantined_at IS NOT NULL",
        )

    with op.batch_alter_table("stock_transfers", recreate="always") as batch_op:
        batch_op.add_column(sa.Column("request_group_id", sa.String(length=48), nullable=True))
        batch_op.create_index("ix_transfers_request_group", ["request_group_id"], unique=False)


def downgrade() -> None:
    """Safely revert Step 2B schema refinements if no insufficient_evidence rows exist."""
    bind = op.get_bind()
    insufficient_count = bind.execute(
        sa.text("SELECT COUNT(*) FROM stockout_events WHERE cause = 'insufficient_evidence'")
    ).scalar_one()
    if insufficient_count > 0:
        raise RuntimeError(
            f"Downgrade to 0001 aborted: {insufficient_count} stockout_events row(s) have "
            "cause='insufficient_evidence', which violates 0001_initial_schema. "
            "Resolve or reclassify those rows before downgrading."
        )

    with op.batch_alter_table("stock_transfers", recreate="always") as batch_op:
        batch_op.drop_index("ix_transfers_request_group")
        batch_op.drop_column("request_group_id")

    with op.batch_alter_table("inventory_batches", recreate="always") as batch_op:
        batch_op.drop_constraint(
            op.f("ck_inventory_batches_quarantined_at_required"),
            type_="check",
        )
        batch_op.drop_column("quarantined_at")

    with op.batch_alter_table("daily_consumption", recreate="always") as batch_op:
        batch_op.drop_constraint(
            op.f("ck_daily_consumption_usable_lte_closing_stock"),
            type_="check",
        )
        batch_op.drop_constraint(
            op.f("ck_daily_consumption_usable_closing_stock_non_negative"),
            type_="check",
        )
        batch_op.drop_column("usable_closing_stock")

    with op.batch_alter_table("stockout_events", recreate="always") as batch_op:
        batch_op.drop_constraint(
            op.f("ck_stockout_events_stockout_cause_valid"),
            type_="check",
        )
        batch_op.create_check_constraint(
            op.f("ck_stockout_events_stockout_cause_valid"),
            OLD_CAUSE_CHECK,
        )
