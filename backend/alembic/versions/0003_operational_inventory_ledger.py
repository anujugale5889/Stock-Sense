"""Additive operational inventory transaction ledger (preserves historical daily_consumption).

Revision ID: 0003_operational_inventory_ledger
Revises: 0002_step2b_observability_refinements
Create Date: 2026-12-09
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0003_operational_inventory_ledger"
down_revision: Union[str, Sequence[str], None] = "0002_step2b_observability_refinements"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create additive inventory_transactions table without modifying existing seeded tables."""
    op.create_table(
        "inventory_transactions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("facility_id", sa.String(length=32), nullable=False),
        sa.Column("medicine_id", sa.String(length=32), nullable=False),
        sa.Column("batch_id", sa.Integer(), nullable=False),
        sa.Column("transaction_type", sa.String(length=24), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("batch_quantity_before", sa.Integer(), nullable=False),
        sa.Column("batch_quantity_after", sa.Integer(), nullable=False),
        sa.Column("transaction_date", sa.Date(), nullable=False),
        sa.Column("reference_code", sa.String(length=64), nullable=True),
        sa.Column("notes", sa.String(length=255), nullable=True),
        sa.Column("recorded_by", sa.String(length=80), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "transaction_type IN ('receipt', 'adjustment_gain', 'adjustment_loss', 'transfer_in', 'transfer_out')",
            name=op.f("ck_inventory_transactions_inv_tx_type_valid"),
        ),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_inventory_transactions_inv_tx_quantity_positive")),
        sa.CheckConstraint(
            "batch_quantity_before >= 0",
            name=op.f("ck_inventory_transactions_inv_tx_before_non_negative"),
        ),
        sa.CheckConstraint(
            "batch_quantity_after >= 0",
            name=op.f("ck_inventory_transactions_inv_tx_after_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["batch_id"],
            ["inventory_batches.id"],
            name=op.f("fk_inventory_transactions_batch_id_inventory_batches"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["facility_id"],
            ["facilities.id"],
            name=op.f("fk_inventory_transactions_facility_id_facilities"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["medicine_id"],
            ["medicines.id"],
            name=op.f("fk_inventory_transactions_medicine_id_medicines"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inventory_transactions")),
    )
    op.create_index(
        "ix_inv_tx_fac_med_date",
        "inventory_transactions",
        ["facility_id", "medicine_id", "transaction_date"],
        unique=False,
    )
    op.create_index("ix_inv_tx_batch", "inventory_transactions", ["batch_id"], unique=False)


def downgrade() -> None:
    """Safely revert inventory_transactions table only when no rows have been recorded."""
    bind = op.get_bind()
    tx_count = bind.execute(sa.text("SELECT COUNT(*) FROM inventory_transactions")).scalar_one()
    if tx_count > 0:
        raise RuntimeError(
            f"Downgrade to 0002 aborted: inventory_transactions contains {tx_count} row(s). "
            "Export or clear ledger entries before downgrading."
        )
    op.drop_index("ix_inv_tx_batch", table_name="inventory_transactions")
    op.drop_index("ix_inv_tx_fac_med_date", table_name="inventory_transactions")
    op.drop_table("inventory_transactions")
