"""命令行入口：buzzhive <命令>。

buzzhive sources                 列出目录中的数据源与 Feed（不需要数据库）
buzzhive preview <feed>          直接抓一次并打印结果（不需要数据库）
buzzhive record [feed ...]       录制样本（不需要数据库）
buzzhive sync                    把目录同步到数据库
buzzhive fetch [feed ...]        抓取并入库；不给参数则抓取全部
buzzhive status                  各 Feed 的运行状况
buzzhive board <feed> [--at T]   查看榜单；--at 回看某一时刻
buzzhive stories [--at T]        各平台合成的一条主榜：同一件事只出现一次
buzzhive brief [--kind K] [--period P] [--scope S]
                                 生成一篇解读（日报或周报）并打印出来
buzzhive worker                  启动工作进程（定时抓取）
buzzhive api                     启动 HTTP 接口（前端构建过的话，网页也在这里）
buzzhive openapi                 打印接口定义（OpenAPI），前端据此生成类型
"""

import argparse
import asyncio
import json
import sys
import unicodedata
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from buzzhive.editorial.domain.draft import strip_citations
from buzzhive.editorial.domain.edition import Edition, EditionStatus
from buzzhive.editorial.domain.errors import RequestRefused
from buzzhive.editorial.domain.period import EditionKind, Period
from buzzhive.editorial.domain.report import file_name
from buzzhive.entrypoints.bootstrap import Container, build_container
from buzzhive.ingestion.adapters.http.cassette import CassetteStore, RecordingHttpGateway
from buzzhive.ingestion.application.catalog_usecases import PreviewFeed
from buzzhive.ingestion.domain.errors import SourceError
from buzzhive.platform.logging import configure_logging
from buzzhive.platform.settings import get_settings

LOCAL_TZ = ZoneInfo(get_settings().display_timezone)

# ---------------------------------------------------------------- 输出辅助


def _width(text: str) -> int:
    """终端显示宽度：中日韩字符占两格。"""
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)


def _fit(text: str, width: int) -> str:
    """截断或补空格到指定的显示宽度。"""
    out = ""
    used = 0
    for ch in text:
        w = 2 if unicodedata.east_asian_width(ch) in "WF" else 1
        if used + w > width - 1 and _width(text) > width:
            out += "…"
            used += 1
            break
        out += ch
        used += w
    return out + " " * max(0, width - used)


def _table(headers: Sequence[str], widths: Sequence[int], rows: Sequence[Sequence[str]]) -> None:
    print("  ".join(_fit(h, w) for h, w in zip(headers, widths, strict=True)))
    print("  ".join("-" * w for w in widths))
    for row in rows:
        print("  ".join(_fit(cell, w) for cell, w in zip(row, widths, strict=True)).rstrip())


def _time(moment: datetime | None) -> str:
    return "-" if moment is None else moment.astimezone(LOCAL_TZ).strftime("%m-%d %H:%M")


def _heat(value: float | None) -> str:
    if value is None:
        return "-"
    if value >= 1e8:
        return f"{value / 1e8:.1f}亿"
    if value >= 1e4:
        return f"{value / 1e4:.1f}万"
    return f"{value:.0f}"


def _interval(seconds: int) -> str:
    if seconds % 3600 == 0:
        return f"{seconds // 3600}h"
    return f"{seconds // 60}m" if seconds >= 60 else f"{seconds}s"


def _parse_moment(text: str) -> datetime:
    """解析 --at 参数。不带时区时按展示时区（默认北京时间）理解。"""
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=LOCAL_TZ)
    return moment.astimezone(UTC)


# ---------------------------------------------------------------- 命令


async def cmd_sources(c: Container, args: argparse.Namespace) -> int:
    rows = [
        [
            source.category,
            feed.slug,
            feed.name,
            feed.kind.value,
            feed.adapter,
            _interval(int(feed.interval.total_seconds())),
        ]
        for source in c.catalog.sources()
        for feed in source.feeds
    ]
    _table(["领域", "Feed", "名称", "类型", "适配器", "周期"], [8, 24, 24, 8, 18, 5], rows)
    print(f"\n共 {len(c.catalog.sources())} 个数据源，{len(rows)} 个 Feed")
    return 0


async def cmd_preview(c: Container, args: argparse.Namespace) -> int:
    try:
        preview = await c.preview_feed.execute(args.feed)
    except SourceError as exc:
        print(f"抓取失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    rows = [
        [
            "-" if e.rank is None else str(e.rank),
            _heat(e.heat),
            _time(e.published_at),
            e.title,
        ]
        for e in preview.entries[: args.limit]
    ]
    print(f"{preview.feed.name}（{preview.feed.slug}），共 {len(preview.entries)} 条\n")
    _table(["位次", "热度", "发布时间", "标题"], [4, 9, 11, 80], rows)
    return 0


async def cmd_record(c: Container, args: argparse.Namespace) -> int:
    """访问真实数据源并把响应存成录像，供契约测试与回放模式使用。"""
    store = CassetteStore(c.settings.cassette_dir)
    recorder = PreviewFeed(
        catalog=c.catalog,
        registry=c.registry,
        gateway=RecordingHttpGateway(c.http, store, c.clock),
        clock=c.clock,
    )
    slugs = args.feeds or [feed.slug for _, feed in recorder.feed_defs()]
    failed = 0
    for slug in slugs:
        try:
            preview = await recorder.execute(slug)
            print(f"  ✓ {slug:<26} {len(preview.entries):>3} 条 → {store.path(slug)}")
        except (SourceError, LookupError) as exc:
            failed += 1
            print(f"  ✗ {slug:<26} {type(exc).__name__}: {exc}")
    print(f"\n录制完成：成功 {len(slugs) - failed}，失败 {failed}")
    return 1 if failed else 0


async def cmd_sync(c: Container, args: argparse.Namespace) -> int:
    result = await c.sync_catalog.execute()
    print(
        f"目录已同步：数据源 {result.sources} 个，新增 Feed {result.feeds_created} 个，"
        f"更新 {result.feeds_updated} 个，下线 {result.feeds_retired} 个"
    )
    return 0


async def cmd_fetch(c: Container, args: argparse.Namespace) -> int:
    await c.sync_catalog.execute()
    slugs: list[str] = args.feeds or [s.slug for s in await c.feed_status.list_status()]

    async def fetch_one(slug: str) -> list[str]:
        async with c.ingestion_uow() as uow:
            feed = await uow.feeds.get_by_slug(slug)
        if feed is None:
            return [slug, "不存在", "-", "-", ""]
        report = await c.fetch_feed.execute(feed.id)
        return [
            slug,
            report.outcome.value,
            str(report.entry_count),
            f"{report.duration_ms}ms",
            report.error or "",
        ]

    semaphore = asyncio.Semaphore(c.settings.fetch_concurrency)

    async def bounded(slug: str) -> list[str]:
        async with semaphore:
            return await fetch_one(slug)

    rows = await asyncio.gather(*(bounded(slug) for slug in slugs))
    delivered = await c.relay.drain()  # 把刚产生的事件投递给内容上下文，完成入库
    _table(["Feed", "结果", "条数", "耗时", "错误"], [26, 10, 5, 8, 60], rows)
    ok = sum(1 for row in rows if row[1] in {"changed", "unchanged"})
    print(f"\n成功 {ok} / {len(rows)}，已入库事件 {delivered} 个")
    return 0 if ok == len(rows) else 1


async def cmd_status(c: Container, args: argparse.Namespace) -> int:
    rows = [
        [
            s.category,
            s.slug,
            "启用" if s.enabled else "停用",
            s.breaker_state,
            str(s.consecutive_failures),
            _interval(s.interval_sec),
            _time(s.last_success_at),
            _time(s.next_run_at),
            s.last_error or "",
        ]
        for s in await c.feed_status.list_status()
    ]
    _table(
        ["领域", "Feed", "开关", "熔断", "连败", "周期", "上次成功", "下次抓取", "最近错误"],
        [8, 24, 4, 9, 4, 5, 11, 11, 40],
        rows,
    )
    return 0


async def cmd_board(c: Container, args: argparse.Namespace) -> int:
    at = _parse_moment(args.at) if args.at else None
    view = await c.boards.board(args.feed, at=at, limit=args.limit)
    if view is None:
        print(f"没有这个 Feed：{args.feed}", file=sys.stderr)
        return 1
    when = f"，快照时间 {_time(view.captured_at)}" if view.captured_at else ""
    print(f"{view.feed.name}（{view.feed.source_name}）{when}\n")
    if not view.entries:
        print("这个时刻还没有数据。先运行 buzzhive fetch。")
        return 0
    rows = [
        [
            "-" if e.rank is None else str(e.rank),
            _heat(e.heat),
            _time(e.published_at or e.first_seen_at),
            e.title,
        ]
        for e in view.entries
    ]
    _table(["位次", "热度", "时间", "标题"], [4, 9, 11, 80], rows)
    return 0


async def cmd_stories(c: Container, args: argparse.Namespace) -> int:
    at = _parse_moment(args.at) if args.at else None
    result = await c.list_stories.execute(at=at, category=args.category)
    if result is None:
        print(f"没有这个领域：{args.category}", file=sys.stderr)
        return 1
    if not result.stories:
        print("这个时刻还没有数据。先运行 buzzhive fetch。")
        return 0
    multi = sum(1 for story in result.stories if story.sources > 1)
    print(f"{len(result.stories)} 件事，其中 {multi} 件同时出现在几个平台\n")
    names = {feed.slug: feed.source_name for feed in result.feeds}
    rows = [
        [
            str(index),
            str(story.heat),
            "，".join(dict.fromkeys(names.get(m.feed.slug, m.feed.slug) for m in story.members)),
            story.members[0].entry.title,
        ]
        for index, story in enumerate(result.stories[: args.limit], start=1)
    ]
    _table(["名次", "热度", "平台", "标题"], [4, 4, 26, 70], rows)
    return 0


async def cmd_brief(c: Container, args: argparse.Namespace) -> int:
    """生成一份解读报告，存成 PDF。与网页上点「生成」走的是同一批用例，只是在本进程里直接跑完。"""
    kind = EditionKind(args.kind)
    period_key = args.period or Period.containing(kind, c.clock.now(), c.editorial_tz).key
    try:
        requested = await c.request_edition.execute(
            scope_key=args.scope, kind=kind, period_key=period_key
        )
    except RequestRefused as exc:
        print(f"不能生成：{exc}", file=sys.stderr)
        return 1
    print(
        f"{requested.scope_label} · {requested.period.label} · 第 {requested.revision} 版"
        f"（{c.model.name or '没有配置模型，按规则生成简版'}）",
        file=sys.stderr,
    )

    # 自己领取、自己执行。如果别的进程（worker 或接口）抢先领走了，就等它写完。
    while True:
        edition = await c.editions.get(requested.id)
        if edition is None or not edition.active:
            break
        claimed = await c.claim_edition.execute()
        if claimed is None:
            await asyncio.sleep(1)
        else:
            await c.run_edition.execute(claimed)

    if edition is None or edition.status is not EditionStatus.PUBLISHED or edition.draft is None:
        print(f"没有生成出来：{edition.error if edition else '这一版不见了'}", file=sys.stderr)
        return 1

    draft = edition.draft
    report = await c.editions.report(edition.id)
    if report is None:
        print("这一版没有排好的报告", file=sys.stderr)
        return 1
    name = file_name(report.scope_label, report.kind, report.period_key, report.revision)
    target = Path(args.out) if args.out else Path(name)
    if target.is_dir():
        target = target / name
    target.write_bytes(report.pdf)
    pages = edition.report.pages if edition.report else 0
    print(f"{target.resolve()}（{pages} 页，{len(report.pdf) / 1024:.0f} KB）")
    if not args.text:
        _footer(edition)
        return 0

    def plain(text: str) -> str:
        return strip_citations(text) if args.plain else text

    print(f"\n{draft.headline}\n{'=' * _width(draft.headline)}\n")
    print(plain(draft.lead))
    if draft.highlights:
        print("\n要点")
        for line in draft.highlights:
            print(f"  · {plain(line)}")
    for section in draft.sections:
        print(f"\n【{section.title}】{section.kicker}")
        for paragraph in section.paragraphs:
            print(f"  {plain(paragraph)}")
    if draft.watch:
        print("\n接下来留意")
        for line in draft.watch:
            print(f"  · {plain(line)}")
    if not args.plain:
        print("\n素材")
        for material in edition.materials:
            if material.ref in draft.refs:
                lead = material.story.lead
                print(f"  [{material.ref}] {lead.source_name}：{material.story.title}  {lead.url}")
    if edition.notes:
        print("\n校对提醒")
        for note in edition.notes:
            print(f"  · {note}")
    _footer(edition)
    return 0


def _footer(edition: Edition) -> None:
    stats, usage = edition.stats, edition.usage
    if stats is None or usage is None:
        return
    print(
        f"{stats.sources} 个平台 · {stats.stories} 件事 · 入选 {stats.selected} 件 · "
        f"截至 {_time(edition.cutoff)}{'' if edition.final else '（未定稿）'}\n"
        f"撰写：{edition.model or '规则模板'} · 调用 {usage.calls} 次 · "
        f"输入 {usage.prompt_tokens} / 输出 {usage.completion_tokens} token · "
        f"{usage.duration_ms / 1000:.1f} 秒",
        file=sys.stderr,
    )
    for note in edition.notes:
        print(f"  · {note}", file=sys.stderr)


async def cmd_worker(c: Container, args: argparse.Namespace) -> int:
    from buzzhive.entrypoints.worker import run_worker

    await run_worker(c)
    return 0


# ---------------------------------------------------------------- 入口


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="buzzhive", description="BuzzHive 资讯采集")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("sources", help="列出目录中的数据源与 Feed").set_defaults(run=cmd_sources)

    preview = sub.add_parser("preview", help="直接抓一次并打印，不读写数据库")
    preview.add_argument("feed")
    preview.add_argument("--limit", type=int, default=20)
    preview.set_defaults(run=cmd_preview)

    record = sub.add_parser("record", help="录制样本，供测试与回放模式使用")
    record.add_argument("feeds", nargs="*")
    record.set_defaults(run=cmd_record)

    sub.add_parser("sync", help="把目录同步到数据库").set_defaults(run=cmd_sync)

    fetch = sub.add_parser("fetch", help="抓取并入库；不给参数则抓取全部")
    fetch.add_argument("feeds", nargs="*")
    fetch.set_defaults(run=cmd_fetch)

    sub.add_parser("status", help="各 Feed 的运行状况").set_defaults(run=cmd_status)

    board = sub.add_parser("board", help="查看榜单")
    board.add_argument("feed")
    board.add_argument("--at", help="回看某一时刻，如 2026-12-11T08:00（默认北京时间）")
    board.add_argument("--limit", type=int, default=30)
    board.set_defaults(run=cmd_board)

    stories = sub.add_parser("stories", help="各平台合成的一条主榜")
    stories.add_argument("--at", help="回看某一时刻，如 2026-12-11T08:00（默认北京时间）")
    stories.add_argument("--category", choices=["general", "tech", "finance"])
    stories.add_argument("--limit", type=int, default=30)
    stories.set_defaults(run=cmd_stories)

    brief = sub.add_parser("brief", help="生成一份解读报告（日报或周报），存成 PDF")
    brief.add_argument("--kind", choices=["daily", "weekly"], default="daily")
    brief.add_argument(
        "--period", help="哪一期：日报如 2026-12-12，周报如 2026-W50；默认是当前这一期"
    )
    brief.add_argument("--scope", default="all", help="范围：all、category:tech、source:weibo")
    brief.add_argument("--out", help="PDF 存到哪里（文件或目录）；默认存在当前目录")
    brief.add_argument("--text", action="store_true", help="同时把正文打印出来")
    brief.add_argument("--plain", action="store_true", help="打印正文时不显示素材编号")
    brief.set_defaults(run=cmd_brief)

    sub.add_parser("worker", help="启动工作进程（定时抓取）").set_defaults(run=cmd_worker)
    sub.add_parser("api", help="启动 HTTP 接口").set_defaults(run=None)
    sub.add_parser("openapi", help="打印接口定义（OpenAPI）").set_defaults(run=None)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    settings = get_settings()

    if args.command == "openapi":
        from buzzhive.entrypoints.api import create_app

        # 只生成文档，不启动应用，所以不需要数据库
        print(json.dumps(create_app().openapi(), ensure_ascii=False, indent=2))
        return 0

    configure_logging(settings.log_level)

    if args.command == "api":
        import uvicorn

        uvicorn.run(
            "buzzhive.entrypoints.api:create_app",
            factory=True,
            host=settings.api_host,
            port=settings.api_port,
        )
        return 0

    async def run() -> int:
        container = build_container(settings)
        try:
            return await args.run(container, args)
        finally:
            await container.aclose()

    return asyncio.run(run())


if __name__ == "__main__":
    sys.exit(main())
