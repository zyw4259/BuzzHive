"""内容上下文的表定义。"""

from sqlalchemy import (
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB

from buzzhive.platform.db import metadata

items = Table(
    "items",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("source_id", Uuid, ForeignKey("sources.id"), nullable=False),
    Column("external_id", Text, nullable=False),
    Column("item_type", Text, nullable=False),
    Column("title", Text, nullable=False),
    Column("url", Text, nullable=False),
    Column("canonical_url", Text, nullable=False),
    Column("excerpt", Text),
    Column("author", Text),
    Column("published_at", DateTime(timezone=True)),
    Column("heat", Float),  # 平台原始热度的最新值
    Column("extra", JSONB, nullable=False),
    Column("first_seen_at", DateTime(timezone=True), nullable=False),
    Column("last_seen_at", DateTime(timezone=True), nullable=False),
    # 条目的身份：同一数据源内 external_id 唯一。写入即去重。
    UniqueConstraint("source_id", "external_id"),
)
Index("ix_items_source_first_seen", items.c.source_id, items.c.first_seen_at.desc())
Index("ix_items_canonical_url", items.c.canonical_url)

# 条目在某个 Feed 上的在榜记录。查「上榜多久、最高到过第几」不必扫描快照。
feed_entries = Table(
    "feed_entries",
    metadata,
    Column("feed_id", Uuid, ForeignKey("feeds.id"), primary_key=True),
    Column("item_id", Uuid, ForeignKey("items.id"), primary_key=True),
    Column("first_seen_at", DateTime(timezone=True), nullable=False),
    Column("last_seen_at", DateTime(timezone=True), nullable=False),
    Column("best_rank", Integer),
    Column("last_rank", Integer),
)
Index("ix_feed_entries_feed_last_seen", feed_entries.c.feed_id, feed_entries.c.last_seen_at.desc())

# 榜单快照：某榜单在某一时刻的完整位次。时光机的数据基础。
rank_snapshots = Table(
    "rank_snapshots",
    metadata,
    Column("feed_id", Uuid, ForeignKey("feeds.id"), primary_key=True),
    Column("captured_at", DateTime(timezone=True), primary_key=True),
    Column("rank", Integer, primary_key=True),
    Column("item_id", Uuid, ForeignKey("items.id"), nullable=False),
    Column("heat_value", Float),
)
Index("ix_rank_snapshots_item_captured", rank_snapshots.c.item_id, rank_snapshots.c.captured_at)
