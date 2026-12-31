"""read_tx_projection: related_group_id — 关联账单分组

同一账本内 related_group_id 相同的交易互为「关联记录」(支付宝分账场景)。
nullable,不做历史数据回填,避免制造错误关联。

Revision ID: 0030_tx_related_group_id
Revises: 0029_account_exclude_from_total
Create Date: 2026-12-30
"""

import sqlalchemy as sa
from alembic import op


revision = "0030_tx_related_group_id"
down_revision = "0029_account_exclude_from_total"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "read_tx_projection",
        sa.Column("related_group_id", sa.String(255), nullable=True),
    )
    op.create_index(
        "ix_read_tx_ledger_related_group",
        "read_tx_projection",
        ["ledger_id", "related_group_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_read_tx_ledger_related_group", table_name="read_tx_projection")
    op.drop_column("read_tx_projection", "related_group_id")
