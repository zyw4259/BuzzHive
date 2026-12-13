"""edition_reports：每一版解读排好的 PDF；解读只由读者触发，去掉 trigger 列

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "edition_reports",
        sa.Column("edition_id", sa.Uuid(), nullable=False),
        sa.Column("pdf", sa.LargeBinary(), nullable=False),
        sa.Column("cover", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["edition_id"], ["editions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("edition_id"),
    )
    op.add_column(
        "editions",
        sa.Column("report", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    # 解读只在读者要的时候才生成，不再有「自动出刊」这个来源
    op.drop_column("editions", "trigger")


def downgrade() -> None:
    op.add_column(
        "editions",
        sa.Column("trigger", sa.Text(), server_default="manual", nullable=False),
    )
    op.alter_column("editions", "trigger", server_default=None)
    op.drop_column("editions", "report")
    op.drop_table("edition_reports")
