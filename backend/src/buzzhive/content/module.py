"""榜单模块。实时、回看、滚动榜与报告取材共享同一套查询。"""

from typing import Any

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from buzzhive.content.adapters.persistence.boards import SqlBoardQuery
from buzzhive.content.adapters.persistence.repositories import SqlBoardRepository, SqlItemRepository
from buzzhive.content.adapters.persistence.windows import SqlWindowQuery
from buzzhive.content.application.ingest_entries import ingest_entries
from buzzhive.content.application.list_stories import ListStories
from buzzhive.content.application.ports import BoardQuery, WindowQuery
from buzzhive.content.application.rolling_boards import RollingBoards
from buzzhive.content.application.window_stories import ListWindowStories
from buzzhive.content.events import ItemsIngested
from buzzhive.ingestion.events import FeedFetched
from buzzhive.shared.clock import Clock


class Content:
    def __init__(self, engine: AsyncEngine, clock: Clock) -> None:
        self.clock = clock
        self.boards: BoardQuery = SqlBoardQuery(engine, clock)
        self.stories = ListStories(self.boards)
        self.windows: WindowQuery = SqlWindowQuery(engine)
        self.window_stories = ListWindowStories(self.windows)
        self.rolling = RollingBoards(self.window_stories, clock)


async def ingest_feed(conn: AsyncConnection, payload: dict[str, Any]) -> ItemsIngested | None:
    return await ingest_entries(
        FeedFetched.model_validate(payload), SqlItemRepository(conn), SqlBoardRepository(conn)
    )
