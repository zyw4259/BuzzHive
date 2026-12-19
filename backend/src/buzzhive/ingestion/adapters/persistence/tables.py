"""采集上下文的表定义。"""

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Table,
    Text,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB

from buzzhive.platform.db import metadata

sources = Table(
    "sources",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("slug", Text, nullable=False, unique=True),
    Column("name", Text, nullable=False),
    Column("category", Text, nullable=False),
    Column("homepage", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)

feeds = Table(
    "feeds",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("source_id", Uuid, ForeignKey("sources.id"), nullable=False),
    Column("slug", Text, nullable=False, unique=True),
    Column("name", Text, nullable=False),
    Column("kind", Text, nullable=False),
    Column("item_type", Text, nullable=False),
    Column("adapter", Text, nullable=False),
    Column("config", JSONB, nullable=False),
    Column("min_entries", Integer, nullable=False),
    Column("heat_label", Text),  # 热度数值的含义，只用于展示
    # 调度状态。feeds 表同时就是抓取的「到期表」。
    Column("base_interval_sec", Integer, nullable=False),
    Column("current_interval_sec", Integer, nullable=False),
    Column("next_run_at", DateTime(timezone=True), nullable=False),
    Column("enabled", Boolean, nullable=False, server_default="true"),  # 人工开关
    Column("in_catalog", Boolean, nullable=False, server_default="true"),  # 目录里是否还有
    # 健康状态
    Column("breaker_state", Text, nullable=False, server_default="closed"),
    Column("consecutive_failures", Integer, nullable=False, server_default="0"),
    Column("breaker_cooldown_sec", Integer),
    Column("breaker_retry_at", DateTime(timezone=True)),
    Column("unchanged_streak", Integer, nullable=False, server_default="0"),
    Column("last_content_hash", Text),
    Column("last_attempt_at", DateTime(timezone=True)),
    Column("last_success_at", DateTime(timezone=True)),
    Column("last_error", Text),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)
# 调度器每次只按 next_run_at 取到期的、启用中的 Feed。
Index(
    "ix_feeds_due",
    feeds.c.next_run_at,
    postgresql_where=feeds.c.enabled & feeds.c.in_catalog,
)

fetch_runs = Table(
    "fetch_runs",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("feed_id", Uuid, ForeignKey("feeds.id"), nullable=False),
    Column("started_at", DateTime(timezone=True), nullable=False),
    Column("finished_at", DateTime(timezone=True), nullable=False),
    Column("outcome", Text, nullable=False),
    Column("entry_count", Integer, nullable=False),
    Column("duration_ms", Integer, nullable=False),
    Column("content_hash", Text),
    Column("error", Text),
)
Index("ix_fetch_runs_feed_started", fetch_runs.c.feed_id, fetch_runs.c.started_at.desc())

# 空榜没有位次行。回看时还需从抓取记录里定位它，滚动榜则需要额外读到未变化的观测。
_empty_snapshot = (fetch_runs.c.outcome == "changed") & (fetch_runs.c.entry_count == 0)
Index(
    "ix_fetch_runs_empty",
    fetch_runs.c.feed_id,
    fetch_runs.c.finished_at,
    postgresql_where=_empty_snapshot,
)
Index(
    "ix_fetch_runs_observations",
    fetch_runs.c.feed_id,
    fetch_runs.c.finished_at,
    postgresql_where=(fetch_runs.c.outcome == "unchanged") | _empty_snapshot,
)
