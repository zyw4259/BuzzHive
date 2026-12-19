"""按需生成一份解读，保存报告并按参数打印正文。"""

import argparse
import asyncio
import sys
from pathlib import Path

from buzzhive.editorial.domain.draft import strip_citations
from buzzhive.editorial.domain.edition import Edition, EditionStatus
from buzzhive.editorial.domain.errors import RequestRefused
from buzzhive.editorial.domain.period import EditionKind, Period
from buzzhive.editorial.domain.report import file_name
from buzzhive.entrypoints.bootstrap import Container
from buzzhive.entrypoints.terminal import display_width, local_time


async def cmd_brief(c: Container, args: argparse.Namespace) -> int:
    """生成一份解读报告，存成 PDF。与网页上点「生成」走的是同一批用例，只是在本进程里直接跑完。"""
    kind = EditionKind(args.kind)
    period_key = args.period or Period.containing(kind, c.clock.now(), c.editorial.tz).key
    try:
        requested = await c.editorial.request.execute(
            scope_key=args.scope, kind=kind, period_key=period_key
        )
    except RequestRefused as exc:
        print(f"不能生成：{exc}", file=sys.stderr)
        return 1
    print(
        f"{requested.scope_label} · {requested.period.label} · 第 {requested.revision} 版"
        f"（{c.editorial.model_name or '没有配置模型，按规则生成简版'}）",
        file=sys.stderr,
    )

    # 自己领取、自己执行。如果别的进程（worker 或接口）抢先领走了，就等它写完。
    while True:
        edition = await c.editorial.editions.get(requested.id)
        if edition is None or not edition.active:
            break
        claimed = await c.editorial.claim.execute()
        if claimed is None:
            await asyncio.sleep(1)
        else:
            await c.editorial.run.execute(claimed)

    if edition is None or edition.status is not EditionStatus.PUBLISHED or edition.draft is None:
        print(f"没有生成出来：{edition.error if edition else '这一版不见了'}", file=sys.stderr)
        return 1

    draft = edition.draft
    report = await c.editorial.editions.report(edition.id)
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

    print(f"\n{draft.headline}\n{'=' * display_width(draft.headline)}\n")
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
        f"截至 {local_time(edition.cutoff)}{'' if edition.final else '（未定稿）'}\n"
        f"撰写：{edition.model or '规则模板'} · 调用 {usage.calls} 次 · "
        f"输入 {usage.prompt_tokens} / 输出 {usage.completion_tokens} token · "
        f"{usage.duration_ms / 1000:.1f} 秒",
        file=sys.stderr,
    )
    for note in edition.notes:
        print(f"  · {note}", file=sys.stderr)
