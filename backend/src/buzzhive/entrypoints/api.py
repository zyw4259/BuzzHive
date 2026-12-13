"""HTTP 接口（入站适配器）。

与命令行、工作进程调用的是同一批用例和查询，这里只做协议转换。
OpenAPI 文档由 FastAPI 自动生成，启动后见 /docs。
"""

import asyncio
import contextlib
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel

from buzzhive.content.application.list_stories import Story, StoryList
from buzzhive.content.application.ports import BoardView
from buzzhive.entrypoints.api_editions import router as editions_router
from buzzhive.entrypoints.bootstrap import Container, build_container
from buzzhive.entrypoints.deps import ContainerDep
from buzzhive.entrypoints.edition_loop import EditionLoop
from buzzhive.platform.logging import configure_logging
from buzzhive.platform.settings import get_settings

# ---------------------------------------------------------------- 响应模型


class FeedOut(BaseModel):
    slug: str
    name: str
    source_slug: str
    source_name: str
    category: str
    section: str | None
    kind: str
    enabled: bool
    interval_sec: int
    breaker_state: str
    consecutive_failures: int
    next_run_at: datetime
    last_attempt_at: datetime | None
    last_success_at: datetime | None
    last_error: str | None


class FeedRefOut(BaseModel):
    slug: str
    name: str
    kind: str
    item_type: str
    category: str
    source_slug: str
    source_name: str
    source_homepage: str
    heat_label: str | None


class BoardEntryOut(BaseModel):
    item_id: UUID
    rank: int | None
    previous_rank: int | None
    title: str
    url: str
    heat: float | None
    excerpt: str | None
    author: str | None
    published_at: datetime | None
    first_seen_at: datetime
    best_rank: int | None
    extra: dict[str, Any]
    hours: float | None = None


class BoardOut(BaseModel):
    feed: FeedRefOut
    captured_at: datetime | None
    previous_captured_at: datetime | None
    next_captured_at: datetime | None
    entries: list[BoardEntryOut]


class WallOut(BaseModel):
    at: datetime  # 这面墙对应的时刻：回看时是请求的时刻，否则是服务器当前时间
    boards: list[BoardOut]


class StoryMemberOut(BaseModel):
    feed_slug: str  # 详细信息见 StoriesOut.feeds
    item_id: UUID
    rank: int | None
    previous_rank: int | None
    title: str
    url: str
    heat: float | None  # 平台自己的热度数值
    published_at: datetime | None
    first_seen_at: datetime
    extra: dict[str, Any]
    score: float  # 这一条的位次分


class StoryOut(BaseModel):
    id: UUID  # 成员里最早入库的条目的 ID；同一件事在相邻时刻通常不变
    heat: int  # 跨平台热度，0 到 100
    score: float  # 实时位次分或滚动综合分
    hours: float | None = None
    peak_heat: int | None = None
    sources: int  # 出现在几个不同的数据源
    first_seen_at: datetime
    members: list[StoryMemberOut]  # 按位次分从高到低


class StoriesOut(BaseModel):
    at: datetime
    category: str | None
    total: int  # 全部领域合计的事件数
    multi_source: int  # 所选领域跨平台事件数，分页前统计
    counts: dict[str, int]  # 各领域的事件数
    feeds: list[FeedRefOut]  # 参与合并的 Feed
    stories: list[StoryOut]  # 按热度从高到低


class TimelineBucketOut(BaseModel):
    at: datetime
    feeds: int  # 有变化的榜单数
    changes: int  # 变化次数
    new_items: int  # 新上榜的条目数


class TimelineOut(BaseModel):
    since: datetime
    until: datetime
    bucket_seconds: int
    buckets: list[TimelineBucketOut]  # 只含有变化的桶


class SearchHitOut(BaseModel):
    item_id: UUID
    title: str
    url: str
    excerpt: str | None
    feed_slug: str
    feed_name: str
    source_name: str
    category: str
    first_seen_at: datetime
    last_seen_at: datetime
    best_rank: int | None


class FetchRunOut(BaseModel):
    started_at: datetime
    outcome: str
    entry_count: int
    duration_ms: int
    error: str | None


class FetchReportOut(BaseModel):
    feed_slug: str
    outcome: str
    entry_count: int
    duration_ms: int
    next_run_at: datetime
    error: str | None


def _board_out(view: BoardView) -> BoardOut:
    return BoardOut(
        feed=FeedRefOut.model_validate(view.feed, from_attributes=True),
        captured_at=view.captured_at,
        previous_captured_at=view.previous_captured_at,
        next_captured_at=view.next_captured_at,
        entries=[BoardEntryOut.model_validate(e, from_attributes=True) for e in view.entries],
    )


def _story_out(story: Story) -> StoryOut:
    return StoryOut(
        id=story.id,
        heat=story.heat,
        score=story.score,
        hours=story.hours,
        peak_heat=story.peak_heat,
        sources=story.sources,
        first_seen_at=story.first_seen_at,
        members=[
            StoryMemberOut(
                feed_slug=member.feed.slug,
                item_id=member.entry.item_id,
                rank=member.entry.rank,
                previous_rank=member.entry.previous_rank,
                title=member.entry.title,
                url=member.entry.url,
                heat=member.entry.heat,
                published_at=member.entry.published_at,
                first_seen_at=member.entry.first_seen_at,
                extra=member.entry.extra,
                score=member.score,
            )
            for member in story.members
        ],
    )


def _stories_out(result: StoryList, at: datetime, limit: int | None, newest: bool) -> StoriesOut:
    stories = result.stories
    if newest:
        stories = sorted(stories, key=lambda s: s.first_seen_at, reverse=True)
    return StoriesOut(
        at=at,
        category=result.category,
        total=result.total,
        multi_source=sum(s.sources > 1 for s in stories),
        counts=result.counts,
        feeds=[FeedRefOut.model_validate(feed, from_attributes=True) for feed in result.feeds],
        stories=[_story_out(story) for story in stories[:limit]],
    )


# ---------------------------------------------------------------- 参数


def _moment(
    at: Annotated[
        datetime | None, Query(description="回看的时刻（ISO 8601，带时区）；不给即当前")
    ] = None,
) -> datetime | None:
    if at is not None and at.tzinfo is None:
        raise HTTPException(status_code=422, detail="at 必须带时区，例如 2026-12-11T08:00:00+08:00")
    return at


Moment = Annotated[datetime | None, Depends(_moment)]


def _rolling_hours(
    at: Moment,
    hours: Annotated[
        int | None, Query(description="滚动热榜：6、24 或 168 小时；与 at 互斥")
    ] = None,
) -> int | None:
    if hours is not None:
        if hours not in (6, 24, 168):
            raise HTTPException(status_code=422, detail="热榜范围只支持 6、24 或 168 小时")
        if at is not None:
            raise HTTPException(status_code=422, detail="回看快照不能同时指定滚动范围")
    return hours


RollingHours = Annotated[int | None, Depends(_rolling_hours)]


# ---------------------------------------------------------------- 应用


def create_app(container: Container | None = None, *, web_dir: Path | None = None) -> FastAPI:
    """创建应用。

    测试时传入已组装好的容器；正常启动时按环境变量自行组装。
    web_dir 是前端构建产物的目录，里面有 index.html 时一并对外提供。
    """

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        if container is not None:
            yield  # 容器由调用方持有并负责关闭
            return
        settings = get_settings()
        configure_logging(settings.log_level)
        owned = build_container(settings)
        app.state.container = owned
        # 刊期执行器：演示时常常只开接口进程，所以这里也运行一个（设计文档 6.5 节）
        runner: asyncio.Task[None] | None = None
        if settings.edition_runner:
            app.state.edition_loop = EditionLoop(owned)
            runner = asyncio.create_task(app.state.edition_loop.run(), name="edition-loop")
        try:
            yield
        finally:
            if runner is not None:
                app.state.edition_loop.stop()
                with contextlib.suppress(asyncio.CancelledError):
                    await runner
            await owned.aclose()

    app = FastAPI(title="BuzzHive", version="0.3.0", lifespan=lifespan)
    app.state.edition_loop = None
    if container is not None:
        app.state.container = container
    app.include_router(editions_router)

    @app.get("/healthz", tags=["运维"])
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    # ------------------------------------------------------------ 热榜

    @app.get("/api/v1/wall", tags=["热榜"], summary="各平台全站榜的前几条；带 at 参数即时光机")
    async def get_wall(
        c: ContainerDep, at: Moment, limit: Annotated[int, Query(ge=1, le=30)] = 10
    ) -> WallOut:
        views = await c.boards.wall(at=at, limit=limit)
        return WallOut(at=at or c.clock.now(), boards=[_board_out(view) for view in views])

    @app.get(
        "/api/v1/stories",
        tags=["热榜"],
        summary="各平台合成的一条主榜：同一件事只出现一次，按跨平台热度排序；带 at 参数即时光机",
    )
    async def list_stories(
        c: ContainerDep,
        at: Moment,
        hours: RollingHours,
        limit: Annotated[int | None, Query(ge=1)] = None,
        order: Literal["heat", "new"] = "heat",
        category: Annotated[
            str | None, Query(description="只看这个领域：general、tech 或 finance；不给即全部")
        ] = None,
    ) -> StoriesOut:
        if hours is None:
            result = await c.list_stories.execute(at=at, category=category)
        else:
            rolling = await c.rolling.stories(hours, category)
            at, result = rolling if rolling else (None, None)
        if result is None:
            raise HTTPException(status_code=422, detail=f"没有这个领域：{category}")
        return _stories_out(result, at or c.clock.now(), limit, order == "new")

    @app.get("/api/v1/feeds/{slug}/board", tags=["热榜"], summary="单个榜单；带 at 参数即时光机")
    async def get_board(
        slug: str,
        c: ContainerDep,
        at: Moment,
        hours: RollingHours,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
    ) -> BoardOut:
        view = (
            await c.boards.board(slug, at=at, limit=limit)
            if hours is None
            else await c.rolling.board(slug, hours, limit)
        )
        if view is None:
            raise HTTPException(status_code=404, detail=f"没有这个 Feed：{slug}")
        return _board_out(view)

    @app.get("/api/v1/timeline", tags=["热榜"], summary="变化时间线：哪些时段有榜单更新")
    async def get_timeline(
        c: ContainerDep,
        hours: Annotated[int, Query(ge=1, le=24 * 30, description="回看多少小时")] = 24,
        bucket_minutes: Annotated[int, Query(ge=1, le=24 * 60, description="每个时间桶多长")] = 10,
        feed: Annotated[str | None, Query(description="只看这一个 Feed")] = None,
    ) -> TimelineOut:
        bucket = timedelta(minutes=bucket_minutes)
        if timedelta(hours=hours) / bucket > 1000:
            raise HTTPException(status_code=422, detail="时间桶太多，请加大 bucket_minutes")
        until = c.clock.now()
        # 起点对齐到桶的边界，这样返回的每个桶都是完整的一格
        since = _floor(until - timedelta(hours=hours), bucket)
        buckets = await c.boards.timeline(since=since, bucket=bucket, feed_slug=feed)
        if buckets is None:
            raise HTTPException(status_code=404, detail=f"没有这个 Feed：{feed}")
        return TimelineOut(
            since=since,
            until=until,
            bucket_seconds=int(bucket.total_seconds()),
            buckets=[TimelineBucketOut.model_validate(b, from_attributes=True) for b in buckets],
        )

    @app.get("/api/v1/search", tags=["热榜"], summary="在收录过的条目里按文字查找")
    async def search(
        c: ContainerDep,
        q: Annotated[str, Query(min_length=1, max_length=100)],
        limit: Annotated[int, Query(ge=1, le=100)] = 30,
    ) -> list[SearchHitOut]:
        text = q.strip()
        if not text:
            return []
        hits = await c.boards.search(text, limit=limit)
        return [SearchHitOut.model_validate(hit, from_attributes=True) for hit in hits]

    # ------------------------------------------------------------ 数据源

    @app.get("/api/v1/feeds", tags=["数据源"], summary="全部 Feed 及其运行状况")
    async def list_feeds(c: ContainerDep) -> list[FeedOut]:
        return [
            FeedOut.model_validate(s, from_attributes=True)
            for s in await c.feed_status.list_status()
        ]

    @app.get("/api/v1/feeds/{slug}/runs", tags=["数据源"], summary="最近的抓取记录")
    async def list_runs(
        slug: str, c: ContainerDep, limit: Annotated[int, Query(ge=1, le=200)] = 20
    ) -> list[FetchRunOut]:
        runs = await c.feed_status.recent_runs(slug, limit)
        return [FetchRunOut.model_validate(r, from_attributes=True) for r in runs]

    @app.post("/api/v1/admin/feeds/{slug}/run", tags=["数据源"], summary="立即抓取一次")
    async def run_feed(slug: str, c: ContainerDep) -> FetchReportOut:
        async with c.ingestion_uow() as uow:
            feed = await uow.feeds.get_by_slug(slug)
        if feed is None:
            raise HTTPException(status_code=404, detail=f"没有这个 Feed：{slug}")
        report = await c.fetch_feed.execute(feed.id)
        await c.relay.drain()
        return FetchReportOut.model_validate(report, from_attributes=True)

    # ------------------------------------------------------------ 网页

    site = web_dir if web_dir is not None else _default_web_dir(container)
    if site is not None and (site / "index.html").is_file():
        _serve_web(app, site.resolve())

    return app


def _floor(moment: datetime, bucket: timedelta) -> datetime:
    seconds = int(bucket.total_seconds())
    return datetime.fromtimestamp(int(moment.timestamp()) // seconds * seconds, tz=UTC)


def _default_web_dir(container: Container | None) -> Path | None:
    # 传入了容器说明是测试或嵌入使用，由调用方显式决定要不要带网页。
    return None if container is not None else get_settings().web_dir


def _serve_web(app: FastAPI, site: Path) -> None:
    """把前端构建产物挂在根路径下。

    前端是单页应用，/feeds/weibo-hot 这样的地址由浏览器端路由处理，
    所以找不到对应文件的「页面地址」都返回 index.html。
    看起来是在要文件的地址（带扩展名）找不到就是 404：
    否则浏览器要一个已经不存在的脚本，却拿回一张网页，报出来的错误很难看懂。
    """
    index = site / "index.html"

    @app.get("/{path:path}", include_in_schema=False)
    async def web(path: str) -> FileResponse:
        if path.startswith("api/"):
            raise HTTPException(status_code=404, detail="没有这个接口")
        target = (site / path).resolve()
        if path and target.is_file() and target.is_relative_to(site):
            # 带内容哈希的静态资源可以长期缓存
            hashed = target.relative_to(site).parts[0] == "assets"
            cache = "public, max-age=31536000, immutable" if hashed else "no-cache"
            return FileResponse(target, headers={"Cache-Control": cache})
        if "." in path.rsplit("/", 1)[-1]:
            raise HTTPException(status_code=404, detail="没有这个文件")
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
