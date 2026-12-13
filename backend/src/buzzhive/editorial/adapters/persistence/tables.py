"""编辑上下文的表定义。"""

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB

from buzzhive.platform.db import metadata

# 一行是某个范围、某个档期的一版解读。
# 它同时是生成任务的队列：排队、被执行器领取（带租期）、发表或失败，状态都在这一行上，
# 做法与 feeds 表兼作抓取的到期表一样。
# 成品（content、materials、stats）整体读、整体写、发表后不再改，所以存成 JSONB 文档，
# 素材因此是发表那一刻的快照：条目的标题以后变了，这一版看到的仍是当时的。
editions = Table(
    "editions",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("scope", Text, nullable=False),  # all、category:tech、source:weibo
    Column("scope_label", Text, nullable=False),
    Column("kind", Text, nullable=False),  # daily 或 weekly
    Column("period_key", Text, nullable=False),  # 2026-12-12 或 2026-W50
    Column("period_start", DateTime(timezone=True), nullable=False),
    Column("period_end", DateTime(timezone=True), nullable=False),
    Column("revision", Integer, nullable=False),
    Column("status", Text, nullable=False),  # queued、running、published、failed
    # 任务状态
    Column("requested_at", DateTime(timezone=True), nullable=False),
    Column("attempts", Integer, nullable=False, server_default="0"),
    Column("lease_until", DateTime(timezone=True)),
    Column("started_at", DateTime(timezone=True)),
    Column("finished_at", DateTime(timezone=True)),
    # 生成进度：到了哪一步、各步的读数、写到一半的稿件。每写一次 progress_seq 加一。
    Column("stage", Text),
    Column("progress", JSONB),
    Column("progress_seq", Integer, nullable=False, server_default="0"),
    # 成品
    Column("cutoff", DateTime(timezone=True)),  # 素材截至
    Column("final", Boolean, nullable=False, server_default="false"),  # 档期结束后生成的才是定稿
    Column("content", JSONB),
    Column("materials", JSONB),
    Column("stats", JSONB),
    Column(
        "report", JSONB
    ),  # 排好的 PDF 的概况：页数、字节数、版式版本。PDF 本身在 edition_reports
    # 生成记录
    Column("writer", Text),  # model 或 template
    Column("model", Text),
    Column("prompt_version", Text),
    Column("usage", JSONB),
    Column("notes", JSONB),
    Column("error", Text),
    # 一期可以有多版；修订号在一期之内唯一
    UniqueConstraint("scope", "kind", "period_key", "revision"),
)
# 执行器只扫排队与生成中的，用部分索引保持这次扫描始终很小。
Index(
    "ix_editions_queue",
    editions.c.requested_at,
    postgresql_where=editions.c.status.in_(["queued", "running"]),
)
Index(
    "ix_editions_published",
    editions.c.finished_at.desc(),
    postgresql_where=editions.c.status == "published",
)

# 排好版的报告：一版一行，和这一版在同一个事务里写入，之后不再改。
# 单独放一张表，是因为 PDF 有几百 KB：列表、进度这些频繁的查询读 editions 时碰不到它，
# 只有读者真的打开或下载报告时才读这一行。
edition_reports = Table(
    "edition_reports",
    metadata,
    Column("edition_id", Uuid, ForeignKey("editions.id", ondelete="CASCADE"), primary_key=True),
    Column("pdf", LargeBinary, nullable=False),
    Column("cover", LargeBinary, nullable=False),  # 第一页的预览图（PNG）
    Column("created_at", DateTime(timezone=True), nullable=False),
)
