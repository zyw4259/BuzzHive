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
from collections.abc import Sequence
from contextlib import aclosing

from buzzhive.entrypoints.bootstrap import Container
from buzzhive.entrypoints.brief import cmd_brief
from buzzhive.entrypoints.terminal import (
    format_heat,
    format_interval,
    local_time,
    parse_moment,
    print_table,
)
from buzzhive.ingestion.domain.errors import SourceError
from buzzhive.platform.logging import configure_logging
from buzzhive.platform.settings import get_settings


async def cmd_sources(c: Container, args: argparse.Namespace) -> int:
    rows = [
        [
            source.category,
            feed.slug,
            feed.name,
            feed.kind.value,
            feed.adapter,
            format_interval(int(feed.interval.total_seconds())),
        ]
        for source in c.sources.catalog.sources()
        for feed in source.feeds
    ]
    print_table(["领域", "Feed", "名称", "类型", "适配器", "周期"], [8, 24, 24, 8, 18, 5], rows)
    print(f"\n共 {len(c.sources.catalog.sources())} 个数据源，{len(rows)} 个 Feed")
    return 0


async def cmd_preview(c: Container, args: argparse.Namespace) -> int:
    try:
        preview = await c.sources.preview().execute(args.feed)
    except SourceError as exc:
        print(f"抓取失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    rows = [
        [
            "-" if e.rank is None else str(e.rank),
            format_heat(e.heat),
            local_time(e.published_at),
            e.title,
        ]
        for e in preview.entries[: args.limit]
    ]
    print(f"{preview.feed.name}（{preview.feed.slug}），共 {len(preview.entries)} 条\n")
    print_table(["位次", "热度", "发布时间", "标题"], [4, 9, 11, 80], rows)
    return 0


async def cmd_record(c: Container, args: argparse.Namespace) -> int:
    """访问真实数据源并把响应存成录像，供契约测试与回放模式使用。"""
    store = c.sources.cassettes
    recorder = c.sources.preview(record=True)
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
    result = await c.feeds.sync.execute()
    print(
        f"目录已同步：数据源 {result.sources} 个，新增 Feed {result.feeds_created} 个，"
        f"更新 {result.feeds_updated} 个，下线 {result.feeds_retired} 个"
    )
    return 0


async def cmd_fetch(c: Container, args: argparse.Namespace) -> int:
    await c.feeds.sync.execute()
    slugs: list[str] = args.feeds or [s.slug for s in await c.feeds.status.list_status()]

    async def fetch_one(slug: str) -> list[str]:
        report = await c.feeds.fetch.by_slug(slug)
        if report is None:
            return [slug, "不存在", "-", "-", ""]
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
    print_table(["Feed", "结果", "条数", "耗时", "错误"], [26, 10, 5, 8, 60], rows)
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
            format_interval(s.interval_sec),
            local_time(s.last_success_at),
            local_time(s.next_run_at),
            s.last_error or "",
        ]
        for s in await c.feeds.status.list_status()
    ]
    print_table(
        ["领域", "Feed", "开关", "熔断", "连败", "周期", "上次成功", "下次抓取", "最近错误"],
        [8, 24, 4, 9, 4, 5, 11, 11, 40],
        rows,
    )
    return 0


async def cmd_board(c: Container, args: argparse.Namespace) -> int:
    at = parse_moment(args.at) if args.at else None
    view = await c.content.boards.board(args.feed, at=at, limit=args.limit)
    if view is None:
        print(f"没有这个 Feed：{args.feed}", file=sys.stderr)
        return 1
    when = f"，快照时间 {local_time(view.captured_at)}" if view.captured_at else ""
    print(f"{view.feed.name}（{view.feed.source_name}）{when}\n")
    if not view.entries:
        print("这个时刻还没有数据。先运行 buzzhive fetch。")
        return 0
    rows = [
        [
            "-" if e.rank is None else str(e.rank),
            format_heat(e.heat),
            local_time(e.published_at or e.first_seen_at),
            e.title,
        ]
        for e in view.entries
    ]
    print_table(["位次", "热度", "时间", "标题"], [4, 9, 11, 80], rows)
    return 0


async def cmd_stories(c: Container, args: argparse.Namespace) -> int:
    at = parse_moment(args.at) if args.at else None
    result = await c.content.stories.execute(at=at, category=args.category)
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
    print_table(["名次", "热度", "平台", "标题"], [4, 4, 26, 70], rows)
    return 0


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
        async with aclosing(Container(settings)) as container:
            return await args.run(container, args)

    return asyncio.run(run())


if __name__ == "__main__":
    sys.exit(main())
