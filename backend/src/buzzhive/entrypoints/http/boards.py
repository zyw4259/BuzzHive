"""实时榜、回看、滚动榜和检索路由。"""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from buzzhive.entrypoints.http.board_views import (
    BoardOut,
    SearchHitOut,
    StoriesOut,
    TimelineBucketOut,
    TimelineOut,
    WallOut,
    board_out,
    stories_out,
)
from buzzhive.entrypoints.http.deps import ContentDep

router = APIRouter(prefix="/api/v1", tags=["热榜"])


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


def _floor(moment: datetime, bucket: timedelta) -> datetime:
    seconds = int(bucket.total_seconds())
    return datetime.fromtimestamp(int(moment.timestamp()) // seconds * seconds, tz=UTC)


@router.get("/wall", summary="各平台全站榜的前几条；带 at 参数即时光机")
async def get_wall(
    c: ContentDep, at: Moment, limit: Annotated[int, Query(ge=1, le=30)] = 10
) -> WallOut:
    at = at or c.clock.now()
    views = await c.boards.wall(at=at, limit=limit)
    return WallOut(at=at, boards=[board_out(view) for view in views])


@router.get(
    "/stories",
    summary="各平台合成的一条主榜：同一件事只出现一次，按跨平台热度排序；带 at 参数即时光机",
)
async def list_stories(
    c: ContentDep,
    at: Moment,
    hours: RollingHours,
    limit: Annotated[int | None, Query(ge=1)] = None,
    order: Literal["heat", "new"] = "heat",
    category: Annotated[
        str | None, Query(description="只看这个领域：general、tech 或 finance；不给即全部")
    ] = None,
) -> StoriesOut:
    if hours is None:
        at = at or c.clock.now()
        result = await c.stories.execute(at=at, category=category)
    else:
        rolling = await c.rolling.stories(hours, category)
        at, result = rolling if rolling else (None, None)
    if result is None:
        raise HTTPException(status_code=422, detail=f"没有这个领域：{category}")
    return stories_out(result, at or c.clock.now(), limit, order == "new")


@router.get("/feeds/{slug}/board", summary="单个榜单；带 at 参数即时光机")
async def get_board(
    slug: str,
    c: ContentDep,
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
    return board_out(view)


@router.get("/timeline", summary="变化时间线：哪些时段有榜单更新")
async def get_timeline(
    c: ContentDep,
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


@router.get("/search", summary="在收录过的条目里按文字查找")
async def search(
    c: ContentDep,
    q: Annotated[str, Query(min_length=1, max_length=100)],
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
) -> list[SearchHitOut]:
    text = q.strip()
    if not text:
        return []
    hits = await c.boards.search(text, limit=limit)
    return [SearchHitOut.model_validate(hit, from_attributes=True) for hit in hits]
