"""实时榜和窗口查询共用的 Feed 投影。"""

from typing import Any

from sqlalchemy import Row

from buzzhive.content.application.ports import FeedInfo

FEED_COLUMNS = """
    f.id, f.slug, f.name, f.kind, f.item_type, f.heat_label,
    s.slug AS source_slug, s.name AS source_name, s.homepage AS source_homepage, s.category
"""


def to_feed_info(row: Row[Any]) -> FeedInfo:
    return FeedInfo(
        id=row.id,
        slug=row.slug,
        name=row.name,
        kind=row.kind,
        item_type=row.item_type,
        source_slug=row.source_slug,
        source_name=row.source_name,
        source_homepage=row.source_homepage,
        category=row.category,
        heat_label=row.heat_label,
    )
