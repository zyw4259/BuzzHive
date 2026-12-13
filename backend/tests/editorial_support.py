"""解读相关测试共用的小工具：造候选与素材，造一份能通过校对的模型答案。

只用来造测试数据，不含任何断言。
"""

import itertools
import json
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from buzzhive.editorial.domain.draft import Draft, Section
from buzzhive.editorial.domain.material import (
    Appearance,
    Candidate,
    Dossier,
    number,
    summarize,
)
from buzzhive.editorial.domain.period import EditionKind, Period
from buzzhive.editorial.domain.scope import Scope

TZ = ZoneInfo("Asia/Shanghai")
DAY = Period.parse(EditionKind.DAILY, "2026-12-11", TZ)
WEEK = Period.parse(EditionKind.WEEKLY, "2026-W50", TZ)
NOW = DAY.start + timedelta(hours=16)  # 当地 2026-12-11 16:00，与集成测试的 T0 相同

# 数据源：名字、领域、榜单类型
SOURCES: dict[str, tuple[str, str, str]] = {
    "weibo": ("微博", "general", "ranking"),
    "zhihu": ("知乎", "general", "ranking"),
    "baidu": ("百度", "general", "ranking"),
    "github": ("GitHub", "tech", "ranking"),
    "v2ex": ("V2EX", "tech", "ranking"),
    "hackernews": ("Hacker News", "tech", "ranking"),
    "sina-finance": ("新浪财经", "finance", "stream"),
    "wallstreetcn": ("华尔街见闻", "finance", "stream"),
    "eastmoney": ("东方财富", "finance", "stream"),
}

_ids = itertools.count(1)


def next_id() -> UUID:
    return UUID(int=next(_ids))


def appearance(
    source: str,
    title: str,
    *,
    rank: int | None = 1,
    hours: float = 2.0,
    excerpt: str | None = None,
    label: str | None = None,
) -> Appearance:
    name, category, kind = SOURCES[source]
    ranking = kind == "ranking"
    item_id = next_id()
    return Appearance(
        source_slug=source,
        source_name=name,
        feed_slug=f"{source}-hot",
        feed_name=f"{name}热榜" if ranking else f"{name}快讯",
        feed_kind=kind,
        category=category,
        item_id=item_id,
        title=title,
        url=f"https://{source}.test/{item_id.int}",
        excerpt=excerpt,
        best_rank=rank if ranking else None,
        hours=hours if ranking else 0.0,
        label=label,
        heat=None,
        heat_label=None,
        published_at=None,
    )


def candidate(
    title: str,
    *sources: str,
    score: float = 1.0,
    heat: int = 50,
    hours: float = 2.0,
    rank: int = 1,
    first_seen: datetime | None = None,
    excerpt: str | None = None,
) -> Candidate:
    """一件事。sources 依次是它出现的平台，第一个是代表（得分最高的那一条）。"""
    slugs = sources or ("weibo",)
    appearances = tuple(
        appearance(
            slug,
            title if index == 0 else f"{title}（{SOURCES[slug][0]}的说法）",
            rank=rank + index,
            hours=hours,
            excerpt=excerpt if index == 0 else None,
        )
        for index, slug in enumerate(slugs)
    )
    seen = first_seen or DAY.start + timedelta(hours=1)
    return Candidate(
        id=next_id(),
        heat=heat,
        score=score,
        sources=len(set(slugs)),
        hours=max(appearance.hours for appearance in appearances),  # 快讯没有「在榜」，记为 0
        first_seen_at=seen,
        last_seen_at=seen + timedelta(hours=hours),
        appearances=appearances,
    )


def dossier(
    candidates: Sequence[Candidate],
    *,
    scope: Scope | None = None,
    scope_label: str = "全网",
    period: Period = DAY,
    now: datetime = NOW,
) -> Dossier:
    """把候选全部选上、编号，组成一份材料。"""
    picked = list(candidates)
    return Dossier(
        scope=scope or Scope.all(),
        scope_label=scope_label,
        period=period,
        cutoff=period.cutoff(now),
        final=period.closed(now),
        materials=number(picked),
        stats=summarize(
            picked,
            picked,
            period=period,
            feeds=len({a.feed_slug for c in picked for a in c.appearances}),
            snapshots=6,
            entries=sum(len(c.appearances) for c in picked),
        ),
    )


# 各平台轮流出现的十件事：标题里不带阿拉伯数字，免得和数字核对纠缠在一起
_ROTATION = ("weibo", "github", "sina-finance", "zhihu", "v2ex", "wallstreetcn")
_NAMES = "甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳午未申酉戌亥"


def sample_dossier(
    count: int = 10, *, period: Period = DAY, scope: Scope | None = None, scope_label: str = "全网"
) -> Dossier:
    candidates = [
        candidate(
            f"事件{_NAMES[index % len(_NAMES)]}{'之后' * (index // len(_NAMES))}的标题",
            _ROTATION[index % len(_ROTATION)],
            *(("zhihu",) if index == 0 else ()),
            score=100.0 - index,
            heat=90 - index,
            first_seen=period.start + timedelta(hours=index),
            excerpt="共有 12345 人参与讨论" if index == 0 else None,
        )
        for index in range(count)
    ]
    return dossier(candidates, period=period, scope=scope, scope_label=scope_label)


# ---------------------------------------------------------------- 模型的答案

_PARAGRAPH = (
    "从标题看，这件事在几个平台上都排在前列，各平台的关注点并不完全相同，"
    "讨论集中在事情本身的进展与可能的影响上"
)


def draft_payload(
    refs: Sequence[str] = ("S1", "S2", "S3"), *, headline: str = "几件大事同时在多个平台发酵"
) -> dict[str, Any]:
    """一份结构齐全、每段都有编号、长度都在建议范围内、不含数字的稿件。"""
    a, b, c = (refs[index % len(refs)] for index in range(3))
    return {
        "headline": headline,
        "lead": (
            "这段时间各平台的关注点相当集中，几件事同时出现在不止一个平台，"
            f"热度也一直维持在高位，下面按话题分开来讲。[{a}][{b}]"
        ),
        "highlights": [
            f"头一件事在几个平台同时登上榜单前列。[{a}]",
            f"第二件事主要在一个圈子里热，讨论很集中。[{b}]",
            f"第三件事来得快去得也快，值得记一笔。[{c}]",
        ],
        "sections": [
            {
                "title": "公共话题",
                "kicker": "同一件事，几个平台的说法各有侧重",
                "paragraphs": [f"{_PARAGRAPH}。[{a}][{b}]"],
            },
            {
                "title": "圈内讨论",
                "kicker": "只在一个圈子里热的事",
                "paragraphs": [f"{_PARAGRAPH}，热度来得快也去得快。[{c}]"],
            },
        ],
        "watch": [f"从素材看，这件事接下来可能还会有新的进展。[{a}]"],
    }


def answer(payload: Mapping[str, Any] | None = None, **kwargs: Any) -> str:
    """模型的完整输出：一个 JSON 对象。"""
    return json.dumps(
        payload if payload is not None else draft_payload(**kwargs), ensure_ascii=False
    )


def draft_of(payload: Mapping[str, Any]) -> Draft:
    """把（编号写法已经统一的）稿件对象转成 Draft，用来和发表的结果比较。"""
    return Draft(
        headline=payload["headline"],
        lead=payload["lead"],
        highlights=tuple(payload["highlights"]),
        sections=tuple(
            Section(
                title=section["title"],
                kicker=section["kicker"],
                paragraphs=tuple(section["paragraphs"]),
            )
            for section in payload["sections"]
        ),
        watch=tuple(payload.get("watch", ())),
    )


def payload_of(draft: Draft) -> dict[str, Any]:
    """Draft 转回模型输出的形状，用来把它再送去校对一遍。"""
    return {
        "headline": draft.headline,
        "lead": draft.lead,
        "highlights": list(draft.highlights),
        "sections": [
            {"title": s.title, "kicker": s.kicker, "paragraphs": list(s.paragraphs)}
            for s in draft.sections
        ],
        "watch": list(draft.watch),
    }
