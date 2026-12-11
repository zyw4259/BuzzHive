"""feeds 增加 heat_label：热度数值的含义，供界面展示

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("feeds", sa.Column("heat_label", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("feeds", "heat_label")
