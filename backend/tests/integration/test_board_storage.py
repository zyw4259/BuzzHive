"""榜单查询预算和乱序投递的回归测试，使用真实 PostgreSQL。"""

import json
from datetime import timedelta

import pytest
from sqlalchemy import event

from tests.conftest import T0, TestApp

pytestmark = pytest.mark.integration


async def test_wall_and_stories_each_read_all_platforms_in_one_query(app: TestApp) -> None:
    app.gateway.set_v2ex_board("甲", "乙", "丙")
    await app.fetch("v2ex-hot")
    await app.fetch("weibo-hot")
    engine = app.engine.sync_engine
    statements: list[str] = []

    def count(_conn: object, _cursor: object, statement: str, *_: object) -> None:
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", count)
    try:
        wall = await app.container.content.boards.wall(limit=2)
        assert len(statements) == 1
        assert len(wall) > 2
        assert {view.feed.slug for view in wall if view.entries} == {"v2ex-hot", "weibo-hot"}
        assert all(len(view.entries) <= 2 for view in wall)
        assert (await app.container.content.stories.execute()) is not None
        assert len(statements) == 2
    finally:
        event.remove(engine, "before_cursor_execute", count)


async def test_old_retry_only_extends_history_without_overwriting_latest_data(app: TestApp) -> None:
    app.gateway.set_v2ex_board("甲", "乙", "丙")
    await app.fetch("v2ex-hot", deliver=False)
    await app.execute("UPDATE outbox_events SET next_attempt_at = occurred_at + interval '1 hour'")
    app.clock.advance(timedelta(minutes=30))
    app.gateway.set_v2ex_board("丙", "乙", "甲")
    entries = json.loads(app.gateway.bodies["v2ex-hot"])
    entries[2].update(title="甲（更新）", replies=80, content="新正文")
    app.gateway.bodies["v2ex-hot"] = json.dumps(entries)
    await app.fetch("v2ex-hot")
    app.clock.advance(timedelta(minutes=31))
    assert await app.container.relay.drain() == 1

    latest = await app.container.content.boards.board("v2ex-hot")
    assert latest is not None
    item = latest.entries[2]
    assert (item.title, item.excerpt, item.previous_rank) == ("甲（更新）", "新正文", 1)
    assert (item.first_seen_at, item.best_rank) == (T0, 1)
    assert (
        await app.scalar("SELECT last_rank FROM feed_entries WHERE item_id=:id", id=item.item_id)
        == 3
    )
    assert await app.scalar("SELECT heat FROM items WHERE id=:id", id=item.item_id) == 80
