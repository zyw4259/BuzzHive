"""数据源状态、历史抓取和手动刷新。"""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from buzzhive.entrypoints.http.deps import FeedsDep, RelayDep

router = APIRouter(prefix="/api/v1", tags=["数据源"])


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


@router.get("/feeds", summary="全部 Feed 及其运行状况")
async def list_feeds(c: FeedsDep) -> list[FeedOut]:
    return [FeedOut.model_validate(s, from_attributes=True) for s in await c.status.list_status()]


@router.get("/feeds/{slug}/runs", summary="最近的抓取记录")
async def list_runs(
    slug: str, c: FeedsDep, limit: Annotated[int, Query(ge=1, le=200)] = 20
) -> list[FetchRunOut]:
    runs = await c.status.recent_runs(slug, limit)
    return [FetchRunOut.model_validate(r, from_attributes=True) for r in runs]


@router.post("/admin/feeds/{slug}/run", summary="立即抓取一次")
async def run_feed(slug: str, c: FeedsDep, relay: RelayDep) -> FetchReportOut:
    report = await c.fetch.by_slug(slug)
    if report is None:
        raise HTTPException(status_code=404, detail=f"没有这个 Feed：{slug}")
    await relay.drain()
    return FetchReportOut.model_validate(report, from_attributes=True)
