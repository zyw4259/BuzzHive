"""报告：把一版解读整理成一份可以直接排版的文档（纯逻辑）。

排版引擎只管版面。「正文怎么拆成文字和编号」「节奏图有几根柱子」「在榜时长怎么写」
这些都在这里定好，所以换一个排版引擎不用重写，也能脱离引擎单独测试。
"""

import re
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from buzzhive.editorial.domain.draft import Draft
from buzzhive.editorial.domain.edition import Usage, Writer
from buzzhive.editorial.domain.material import Appearance, Material, WindowStats
from buzzhive.editorial.domain.period import EditionKind, Period
from buzzhive.editorial.domain.projects import project_facts

BRAND = "BuzzHive"
LAYOUT = "a4-5"  # 版式的版本，记在每份报告上；版面有读者看得出的变化时加一
_WEEKDAYS = "一二三四五六日"
_CITATION = re.compile(r"\[(S\d{1,3})\]")
# 汉字与西文、数字之间的空格。排版引擎自己会在这种地方留一个固定的小间距，
# 原文里再有空格就成了两份，两端对齐时还会被拉宽，所以排版前去掉。
_HAN = r"[\u4e00-\u9fff\u3400-\u4dbf]"
_GAP = re.compile(rf"(?<={_HAN}) (?=[A-Za-z0-9])|(?<=[A-Za-z0-9%]) (?={_HAN})")
_NOT_CONFIGURED = "还没有配置模型"
MAX_PLACES = 5  # 素材清单里，一件事至多列出几个平台
HOT_LIMIT = 10  # 「热度前十」列几件


@dataclass(frozen=True, slots=True)
class Run:
    """正文的一小段：要么是文字，要么是一个素材编号。"""

    text: str = ""
    ref: str = ""  # S3；为空表示这一段是文字
    number: str = ""  # 页面上显示的数字：3


@dataclass(frozen=True, slots=True)
class ReportSection:
    title: str
    kicker: str
    paragraphs: tuple[tuple[Run, ...], ...]
    refs: tuple[str, ...]  # 这一栏用到的素材，按出现的先后


@dataclass(frozen=True, slots=True)
class Place:
    """一件素材在某个平台上的那一条。"""

    source: str
    where: str  # 微博热搜 第1名；华尔街见闻 快讯
    title: str
    url: str  # 只放 http(s) 地址；别的一律为空，版面上就不做成链接
    label: str  # 平台自带的标记：沸、热、重要……没有则为空


@dataclass(frozen=True, slots=True)
class ReportMaterial:
    ref: str
    number: str
    title: str
    url: str
    heat: int  # 0 到 100
    sources: int
    standing: str  # 最好的位置：微博热搜 第1名，另在2个平台（间距由排版引擎加）
    duration: str  # 在榜9.5小时；不到半小时、或者是快讯，则为空
    summary: str  # 上面两项连起来：微博热搜 第1名，另在2个平台 · 在榜9.5小时
    cited: bool  # 正文有没有用到
    places: tuple[Place, ...]
    more: int  # 还有几个平台没有列出
    language: str
    rank: int | None
    stars: int | None
    readme: bool


@dataclass(frozen=True, slots=True)
class Bar:
    label: str  # 日报是钟点（0 到 23），周报是星期几（一 到 日）
    value: int  # 这一格里新出现的事件数
    future: bool  # 这一格还没到：素材截止在它之前


@dataclass(frozen=True, slots=True)
class Tally:
    source: str
    stories: int
    selected: int


@dataclass(frozen=True, slots=True)
class ReportStats:
    sources: int
    stories: int
    multi_source: int
    selected: int
    carried: int  # 档期开始时已经在榜上的
    bars: tuple[Bar, ...]
    bar_unit: str  # 小时 或 天
    peak: str  # 新事最多的那一格：10:00–11:00；12月12日 周六。没有则为空
    peak_value: int
    tallies: tuple[Tally, ...]


@dataclass(frozen=True, slots=True)
class ReportDocument:
    brand: str
    title: str  # 全网日报
    scope: str  # 全网
    project_guide: bool
    kind: str  # daily 或 weekly
    kind_label: str  # 日报 或 周报
    period_key: str  # 2026-12-12 或 2026-W50
    issue: str  # 这一期的简称：12-11 或 W50
    issue_label: str  # 周报是「第50周」；日报为空（日期已经在 span 里）
    span: str  # 12月12日 星期六；12月7日—12月13日
    year: str
    revision: int
    final: bool
    cutoff: str  # 素材截至：12月12日 22:43
    published: str  # 2026年12月12日 22:44
    stamp: int  # 发表时刻（Unix 秒）：记在 PDF 的文件信息里，也使同一份文档每次排出的字节相同
    by_model: bool
    writer: str  # 模型名，或「规则模板」
    reason: str  # 没有用上模型的原因；用了模型则为空
    calls: int
    prompt_tokens: int
    completion_tokens: int
    seconds: int
    headline: str
    lead: tuple[Run, ...]
    highlights: tuple[tuple[Run, ...], ...]
    sections: tuple[ReportSection, ...]
    watch: tuple[tuple[Run, ...], ...]
    stats: ReportStats
    materials: tuple[ReportMaterial, ...]
    hottest: tuple[str, ...]  # 热度最高的几件素材的编号，从高到低；热度相同的按入选的先后
    notes: tuple[str, ...]  # 校对提醒

    def to_json(self) -> dict[str, Any]:
        """交给排版引擎的数据：只有字符串、数字、布尔值、列表和字典。"""
        return asdict(self)


def build_report(
    *,
    scope_label: str,
    project_guide: bool = False,
    period: Period,
    revision: int,
    final: bool,
    cutoff: datetime,
    published_at: datetime,
    draft: Draft,
    materials: tuple[Material, ...],
    stats: WindowStats,
    writer: Writer,
    model: str | None,
    usage: Usage,
    notes: tuple[str, ...],
    tz: ZoneInfo,
) -> ReportDocument:
    by_model = writer is Writer.MODEL
    daily = period.kind is EditionKind.DAILY
    kind_label = "日报" if daily else "周报"
    cited = set(draft.refs)
    published = published_at.astimezone(tz)
    # 模板撰写时 notes 里是「为什么没有用上模型」；模型撰写时是校对提醒
    cause = notes[0] if notes and not by_model else ""
    listed = tuple(_material(material, material.ref in cited) for material in materials)
    facts = (
        {m.ref: project_facts(m.story.lead, period.kind) for m in materials}
        if project_guide
        else {}
    )
    return ReportDocument(
        brand=BRAND,
        title=f"{scope_label}{kind_label}",
        scope=scope_label,
        project_guide=project_guide,
        kind=period.kind.value,
        kind_label=kind_label,
        period_key=period.key,
        issue=period.key[5:],
        issue_label="" if daily else f"第{int(period.key[6:])}周",
        span=_span(period),
        year=str(period.first_day.year),
        revision=revision,
        final=final,
        cutoff=_moment(cutoff, tz),
        published=f"{published.year}年{published.month}月{published.day}日 {published:%H:%M}",
        stamp=int(published_at.timestamp()),
        by_model=by_model,
        writer=(model or "模型") if by_model else "规则模板",
        reason="" if by_model else (_NOT_CONFIGURED if cause in ("", _NOT_CONFIGURED) else cause),
        calls=usage.calls,
        prompt_tokens=usage.prompt_tokens,
        completion_tokens=usage.completion_tokens,
        seconds=round(usage.duration_ms / 1000),
        headline=tidy(draft.headline),
        lead=runs(draft.lead),
        highlights=tuple(runs(text) for text in draft.highlights),
        sections=tuple(
            ReportSection(
                title=tidy(section.title),
                kicker=""
                if section.refs and section.kicker == facts.get(section.refs[0])
                else tidy(section.kicker),
                paragraphs=tuple(runs(text) for text in section.paragraphs),
                refs=_refs(section.paragraphs),
            )
            for section in draft.sections
        ),
        watch=tuple(runs(text) for text in draft.watch),
        stats=_stats(stats, period, None if final else cutoff, tz),
        materials=listed,
        # sorted 是稳定的：热度相同的保持入选时的先后
        hottest=tuple(item.ref for item in sorted(listed, key=lambda item: -item.heat)[:HOT_LIMIT]),
        notes=notes if by_model else (),
    )


def runs(text: str) -> tuple[Run, ...]:
    """把一段正文拆成文字与素材编号：「上了热搜[S1][S4]。」→ 文字、S1、S4、文字。"""
    text = tidy(text)
    pieces: list[Run] = []
    cursor = 0
    for match in _CITATION.finditer(text):
        if match.start() > cursor:
            pieces.append(Run(text=text[cursor : match.start()]))
        ref = match.group(1)
        pieces.append(Run(ref=ref, number=ref[1:]))
        cursor = match.end()
    if cursor < len(text):
        pieces.append(Run(text=text[cursor:]))
    return tuple(pieces)


def tidy(text: str) -> str:
    """排版前整理文字：合并连续的空白，去掉汉字与西文、数字之间的空格。"""
    return _GAP.sub("", " ".join(text.split()))


def format_hours(hours: float) -> str:
    """在榜多久：不到半小时不写；9.5 小时；超过两天按天算。"""
    if hours < 0.5:
        return ""
    if hours >= 48:
        return f"在榜{round(hours / 24)}天"
    rounded = round(hours, 1)
    return f"在榜{rounded:g}小时"


def file_name(scope_label: str, kind: EditionKind, period_key: str, revision: int) -> str:
    """下载时的文件名：BuzzHive-全网日报-2026-12-12-v1.pdf。"""
    title = scope_label + ("日报" if kind is EditionKind.DAILY else "周报")
    safe = re.sub(r'[\\/:*?"<>|\s]+', "-", title).strip("-")
    return f"{BRAND}-{safe}-{period_key}-v{revision}.pdf"


# ---------------------------------------------------------------- 内部


def _refs(paragraphs: tuple[str, ...]) -> tuple[str, ...]:
    found: dict[str, None] = {}
    for text in paragraphs:
        for match in _CITATION.finditer(text):
            found.setdefault(match.group(1))
    return tuple(found)


def _material(material: Material, cited: bool) -> ReportMaterial:
    story = material.story
    seen: set[str] = set()
    places: list[Appearance] = []
    for appearance in story.appearances:  # 已按位次分从高到低排好：每个平台取最好的那一条
        if appearance.source_slug not in seen:
            seen.add(appearance.source_slug)
            places.append(appearance)
    lead = places[0]
    parts = [_where(lead)]
    if len(places) > 1:
        parts[0] += f"，另在{len(places) - 1}个平台"
    hours = format_hours(story.hours)
    if hours:
        parts.append(hours)
    return ReportMaterial(
        ref=material.ref,
        number=material.ref[1:],
        title=tidy(story.title),
        url=_link(lead.url),
        heat=story.heat,
        sources=story.sources,
        standing=parts[0],
        duration=hours,
        summary=" · ".join(parts),
        cited=cited,
        places=tuple(
            Place(
                source=item.source_name,
                where=_where(item),
                title=tidy(item.title),
                url=_link(item.url),
                label=item.label or "",
            )
            for item in places[:MAX_PLACES]
        ),
        more=max(0, len(places) - MAX_PLACES),
        language=lead.language or "",
        rank=lead.best_rank,
        stars=int(lead.heat) if lead.source_slug == "github" and lead.heat is not None else None,
        readme=bool(material.readme),
    )


def _where(item: Appearance) -> str:
    if item.best_rank is None:
        return tidy(f"{item.source_name} 快讯")
    return tidy(f"{item.feed_name} 第{item.best_rank}名")


def _link(url: str) -> str:
    """抓来的地址只有是网页地址时才做成链接。"""
    return url if url.startswith(("https://", "http://")) else ""


def _stats(
    stats: WindowStats, period: Period, cutoff: datetime | None, tz: ZoneInfo
) -> ReportStats:
    daily = period.kind is EditionKind.DAILY
    step = timedelta(seconds=stats.bucket_seconds) if stats.bucket_seconds > 0 else None
    counts = dict(stats.rhythm)
    bars: list[Bar] = []
    peak_at: datetime | None = None
    peak_value = 0
    if step is not None:
        at = period.start
        # 补成一条完整的时间轴：日报二十四格，周报七格，没有新事的格子是 0
        while at < period.end and len(bars) < 200:
            local = at.astimezone(tz)
            value = counts.get(at, 0)
            bars.append(
                Bar(
                    label=str(local.hour) if daily else _WEEKDAYS[local.weekday()],
                    value=value,
                    future=cutoff is not None and at >= cutoff,
                )
            )
            if value > peak_value:
                peak_at, peak_value = at, value
            at += step
    peak = ""
    if peak_at is not None and step is not None:
        local = peak_at.astimezone(tz)
        if daily:
            peak = f"{local:%H:%M}–{(local + step):%H:%M}"
        else:
            peak = f"{local.month}月{local.day}日 周{_WEEKDAYS[local.weekday()]}"
    return ReportStats(
        sources=stats.sources,
        stories=stats.stories,
        multi_source=stats.multi_source,
        selected=stats.selected,
        carried=stats.carried,
        bars=tuple(bars),
        bar_unit="小时" if daily else "天",
        peak=peak,
        peak_value=peak_value,
        tallies=tuple(
            Tally(source=tally.source_name, stories=tally.stories, selected=tally.selected)
            for tally in stats.by_source
        ),
    )


def _span(period: Period) -> str:
    first, last = period.first_day, period.last_day
    if period.kind is EditionKind.DAILY:
        return f"{first.month}月{first.day}日 星期{_WEEKDAYS[first.weekday()]}"
    return f"{first.month}月{first.day}日—{last.month}月{last.day}日"


def _moment(moment: datetime, tz: ZoneInfo) -> str:
    local = moment.astimezone(tz)
    return f"{local.month}月{local.day}日 {local:%H:%M}"
