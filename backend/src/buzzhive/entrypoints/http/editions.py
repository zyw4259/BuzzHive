"""解读路由。请求入队后可通过 SSE 订阅进度。"""

import asyncio
import json
from collections.abc import AsyncGenerator
from typing import Annotated
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse

from buzzhive.editorial.application.request_edition import resolve_period, resolve_scope
from buzzhive.editorial.domain.errors import RequestRefused
from buzzhive.editorial.domain.period import EditionKind, Period
from buzzhive.editorial.domain.report import file_name
from buzzhive.entrypoints.http.deps import EditorialDep
from buzzhive.entrypoints.http.edition_models import (
    EditionBriefOut,
    EditionOut,
    EditionRequestIn,
    EditorialOut,
    ShelfOut,
)
from buzzhive.entrypoints.http.edition_views import (
    brief_out,
    edition_out,
    period_out,
    progress_out,
    scope_out,
    slot_out,
)

SSE_INTERVAL = 0.4  # 多久读一次进度
SSE_HEARTBEAT = 15.0  # 没有变化时多久发一次心跳，免得中间的代理把连接掐掉

_REFUSALS = {"invalid": 422, "no_data": 409, "limit": 429}


def _refused(exc: RequestRefused) -> HTTPException:
    return HTTPException(status_code=_REFUSALS.get(exc.reason, 400), detail=str(exc))


# ---------------------------------------------------------------- 接口

router = APIRouter(prefix="/api/v1", tags=["解读"])


@router.get("/editorial", summary="解读功能的现状：用的哪个模型、有哪些范围可选、今天是哪一期")
async def get_editorial(c: EditorialDep) -> EditorialOut:
    now = c.clock.now()
    return EditorialOut(
        model=c.model_name or None,
        timezone=str(c.tz),
        today=period_out(Period.containing(EditionKind.DAILY, now, c.tz)),
        this_week=period_out(Period.containing(EditionKind.WEEKLY, now, c.tz)),
        scopes=[scope_out(info) for info in await c.stories.scopes()],
    )


@router.get("/editions/shelf", summary="报架：某个范围最近的各期，哪些有数据、哪些已有解读")
async def get_shelf(
    c: EditorialDep,
    scope: Annotated[str, Query(description="范围：all、category:tech、source:weibo")] = "all",
) -> ShelfOut:
    try:
        shelf = await c.browse.execute(scope)
    except RequestRefused as exc:
        raise _refused(exc) from exc
    return ShelfOut(
        scope=scope_out(shelf.scope),
        daily=[slot_out(slot) for slot in shelf.daily],
        weekly=[slot_out(slot) for slot in shelf.weekly],
    )


@router.get("/editions", summary="最近发表的解读")
async def list_editions(
    c: EditorialDep, limit: Annotated[int, Query(ge=1, le=50)] = 12
) -> list[EditionBriefOut]:
    return [brief_out(brief) for brief in await c.editions.recent(limit)]


@router.post(
    "/editions",
    status_code=202,
    summary="生成一版解读。立刻返回，生成在后台进行；同一期已在生成时返回那一版",
)
async def request_edition(body: EditionRequestIn, c: EditorialDep, request: Request) -> EditionOut:
    try:
        edition = await c.request.execute(
            scope_key=body.scope, kind=body.kind, period_key=body.period
        )
    except RequestRefused as exc:
        raise _refused(exc) from exc
    loop = getattr(request.app.state, "edition_loop", None)
    if loop is not None:
        loop.wake()  # 本进程里有执行器就马上开始，不等轮询
    return await edition_out(c.editions, edition)


# 路由按声明的先后匹配。下面三条和「/editions/{kind}/{period}」一样都是两段，
# 必须写在它前面：否则会被当成 kind=<id>、period=events，得到一个 422。
_FOREVER = "private, max-age=31536000, immutable"  # 发表之后不再改，浏览器可以一直留着


@router.get(
    "/editions/{edition_id}/report.pdf",
    summary="这一版排好的 PDF 报告。默认在浏览器里打开，加 download=1 存成文件",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}}, 404: {"description": "没有这份报告"}},
)
async def edition_report(
    edition_id: UUID,
    c: EditorialDep,
    download: Annotated[bool, Query(description="存成文件，而不是在浏览器里打开")] = False,
) -> Response:
    report = await c.editions.report(edition_id)
    if report is None:
        raise HTTPException(status_code=404, detail="这一版没有排好的报告")
    name = file_name(report.scope_label, report.kind, report.period_key, report.revision)
    # 文件名里有中文：filename* 给认得它的浏览器，filename 给其余的
    plain = f"BuzzHive-{report.kind.value}-{report.period_key}-v{report.revision}.pdf"
    disposition = "attachment" if download else "inline"
    return Response(
        content=report.pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": (
                f"{disposition}; filename=\"{plain}\"; filename*=UTF-8''{quote(name)}"
            ),
            "Cache-Control": _FOREVER,
        },
    )


@router.get(
    "/editions/{edition_id}/cover.png",
    summary="报告第一页的预览图",
    response_class=Response,
    responses={200: {"content": {"image/png": {}}}, 404: {"description": "没有这份报告"}},
)
async def edition_cover(edition_id: UUID, c: EditorialDep) -> Response:
    cover = await c.editions.cover(edition_id)
    if cover is None:
        raise HTTPException(status_code=404, detail="这一版没有排好的报告")
    return Response(content=cover, media_type="image/png", headers={"Cache-Control": _FOREVER})


@router.get(
    "/editions/{edition_id}/events",
    summary="生成进度（SSE）。每条 progress 消息是一个 ProgressOut；结束时发一条 done",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def edition_events(edition_id: UUID, c: EditorialDep, request: Request) -> StreamingResponse:
    initial = await c.editions.progress(edition_id)
    if initial is None:
        raise HTTPException(status_code=404, detail="没有这一版解读")

    async def stream() -> AsyncGenerator[str]:
        # 进度写在这一版自己的行上，这里定时读，有变化才推。
        # 所以执行器在哪个进程里都一样；断线重连就是重新读这一行，不需要补发。
        last_seq = -1
        quiet = 0.0
        snapshot = initial
        while snapshot is not None and not await request.is_disconnected():
            changed = snapshot.seq != last_seq
            done = snapshot.status in ("published", "failed")
            if changed or done:
                last_seq = snapshot.seq
                quiet = 0.0
                payload = progress_out(snapshot).model_dump_json()
                yield f"event: progress\ndata: {payload}\n\n"
            if done:
                yield f"event: done\ndata: {json.dumps({'status': snapshot.status})}\n\n"
                break
            await asyncio.sleep(SSE_INTERVAL)
            snapshot = await c.editions.progress(edition_id)
            quiet += SSE_INTERVAL
            if quiet >= SSE_HEARTBEAT:
                quiet = 0.0
                yield ": keep-alive\n\n"

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get(
    "/editions/{kind}/{period}",
    summary="某一期的解读。默认取最新的一版；这一期还没有生成过时返回 404",
)
async def get_edition_of(
    kind: EditionKind,
    period: str,
    c: EditorialDep,
    scope: Annotated[str, Query(description="范围：all、category:tech、source:weibo")] = "all",
    revision: Annotated[int | None, Query(ge=1, description="第几版；不给即最新")] = None,
) -> EditionOut:
    try:
        info = await resolve_scope(c.stories, scope)
        resolved = resolve_period(kind, period, c.tz)
    except RequestRefused as exc:
        raise _refused(exc) from exc
    edition = await c.editions.find(info.scope.key, kind, resolved.key, revision)
    if edition is None:
        raise HTTPException(status_code=404, detail="这一期还没有生成过解读")
    return await edition_out(c.editions, edition)


@router.get("/editions/{edition_id}", summary="按 ID 取一版解读")
async def get_edition(edition_id: UUID, c: EditorialDep) -> EditionOut:
    edition = await c.editions.get(edition_id)
    if edition is None:
        raise HTTPException(status_code=404, detail="没有这一版解读")
    return await edition_out(c.editions, edition)
