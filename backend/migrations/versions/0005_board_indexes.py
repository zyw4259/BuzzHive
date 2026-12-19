"""为快照导航和窗口查询建立抓取时间索引。"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_fetch_runs_empty",
        "fetch_runs",
        ["feed_id", "finished_at"],
        postgresql_where=sa.text("outcome = 'changed' AND entry_count = 0"),
    )
    op.create_index(
        "ix_fetch_runs_observations",
        "fetch_runs",
        ["feed_id", "finished_at"],
        postgresql_where=sa.text(
            "outcome = 'unchanged' OR (outcome = 'changed' AND entry_count = 0)"
        ),
    )


def downgrade() -> None:
    op.drop_index("ix_fetch_runs_observations", table_name="fetch_runs")
    op.drop_index("ix_fetch_runs_empty", table_name="fetch_runs")
