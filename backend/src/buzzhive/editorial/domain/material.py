"""素材与选稿（纯逻辑）。见设计文档 6.5 节。

内容上下文给出窗口内的全部事件（候选），这里从中选出这一期的素材并编号。
选稿只用规则：同一个窗口选两次，结果相同。
"""

import math
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from buzzhive.editorial.domain.period import EditionKind, Period
from buzzhive.editorial.domain.scope import Scope, ScopeKind

# 每一期的素材件数
PROJECT_LIMIT = 10
_LIMITS: dict[tuple[bool, EditionKind], int] = {
    (False, EditionKind.DAILY): 40,  # 全网、领域
    (False, EditionKind.WEEKLY): 60,
    (True, EditionKind.DAILY): 30,  # 单个平台
    (True, EditionKind.WEEKLY): 45,
}
# 优先保留前半名额，其余位置允许用分数相近的事件补足领域和平台覆盖。
SOURCE_SHARE = 1.5
MIN_SOURCE_CAP = 2
MIN_RELATIVE_SCORE = 0.5  # 不为凑数引入得分不足自然入围线一半的候选


@dataclass(frozen=True, slots=True)
class Appearance:
    """一件事在某个榜单上的一条。"""

    source_slug: str
    source_name: str
    feed_slug: str
    feed_name: str
    feed_kind: str  # ranking 或 stream
    category: str
    item_id: UUID
    title: str
    url: str
    excerpt: str | None
    best_rank: int | None  # 窗口内的最高位次；快讯没有
    hours: float  # 窗口内在榜的小时数；快讯为 0
    label: str | None  # 平台自带的标记：沸、热、新、重要……
    heat: float | None  # 平台自己的热度数值（窗口内的峰值）
    heat_label: str | None  # 这个数值的含义：热度、播放、星标……
    published_at: datetime | None
    language: str | None = None  # 仓库的主要编程语言


@dataclass(frozen=True, slots=True)
class Candidate:
    """窗口内的一件事，等待选稿。"""

    id: UUID
    heat: int  # 0 到 100：窗口内的最高热度
    score: float  # 窗口得分 W，选稿按它排序
    sources: int  # 出现在几个不同的数据源
    hours: float  # 在榜小时数
    first_seen_at: datetime
    last_seen_at: datetime
    appearances: tuple[Appearance, ...]  # 按位次分从高到低，第一条是代表
    daily_peaks: tuple[tuple[datetime, int], ...] = ()  # 当地各日的起点与峰值热度

    @property
    def lead(self) -> Appearance:
        return self.appearances[0]

    @property
    def title(self) -> str:
        return self.lead.title


@dataclass(frozen=True, slots=True)
class Material:
    """入选的一件事，带编号。模型在正文里用编号指回它。"""

    ref: str  # S1、S2……
    story: Candidate
    readme: str | None = None  # 出刊时补充的项目文档摘录，不参与历史排名


@dataclass(frozen=True, slots=True)
class SourceTally:
    source_slug: str
    source_name: str
    category: str
    stories: int  # 窗口内这个平台上的事件数
    selected: int  # 其中入选的件数


@dataclass(frozen=True, slots=True)
class WindowStats:
    """这一期的概况。全部由规则算出，页面上的数字都取自这里。"""

    feeds: int
    sources: int
    snapshots: int  # 窗口内的榜单快照份数
    entries: int  # 窗口内出现过的条目数
    stories: int  # 聚成的事件数
    multi_source: int  # 其中在不止一个平台出现过的
    selected: int  # 入选的素材件数
    by_source: tuple[SourceTally, ...]
    rhythm: tuple[tuple[datetime, int], ...]  # 各时间桶里新出现的事件数，不含空桶
    bucket_seconds: int  # 时间桶的长度：日报一小时，周报一天
    carried: int = 0  # 档期开始时已经在榜上的事件数：它们不是这一期新出现的，不计入节奏


@dataclass(frozen=True, slots=True)
class Dossier:
    """给撰稿人的全部材料：范围、档期、素材与概况。"""

    scope: Scope
    scope_label: str
    period: Period
    cutoff: datetime  # 素材截至的时刻
    final: bool  # 档期是否已经结束
    materials: tuple[Material, ...]
    stats: WindowStats

    @property
    def refs(self) -> frozenset[str]:
        return frozenset(material.ref for material in self.materials)


# ---------------------------------------------------------------- 选稿


def material_limit(scope: Scope, kind: EditionKind) -> int:
    if scope.is_project_guide:
        return PROJECT_LIMIT
    return _LIMITS[(scope.kind is ScopeKind.SOURCE, kind)]


def select(candidates: Sequence[Candidate], limit: int, *, by_category: bool) -> list[Candidate]:
    """从候选里选出至多 limit 件。candidates 必须已按得分从高到低排好。

    前半按分数直接入围。全网选稿时各领域争取至少一半平均份额，已入围的也算。
    剩余名额按分数选，同平台软上限为平均份额的 1.5 倍。最后按原顺序补齐。
    """
    if limit <= 0 or not candidates:
        return []

    if len(candidates) <= limit:
        return list(candidates)
    threshold = candidates[limit - 1].score * MIN_RELATIVE_SCORE
    eligible = [s.lead for s in candidates if s.score >= threshold]
    sources = len({item.source_slug for item in eligible})
    cap = max(MIN_SOURCE_CAP, math.ceil(SOURCE_SHARE * limit / sources))
    floor = limit // (2 * len({item.category for item in eligible})) if by_category else 0
    protected = (limit + 1) // 2
    chosen = set(range(protected))
    used = Counter(item.source_slug for item in eligible[:protected])
    represented = Counter(item.category for item in eligible[:protected])

    for index, item in enumerate(eligible[protected:], protected):
        if represented[item.category] < floor:
            chosen.add(index)
            used[item.source_slug] += 1
            represented[item.category] += 1

    for index, item in enumerate(eligible[protected:], protected):
        if len(chosen) >= limit:
            break
        if index not in chosen and used[item.source_slug] < cap:
            chosen.add(index)
            used[item.source_slug] += 1

    for index in range(len(candidates)):
        if len(chosen) >= limit:
            break
        chosen.add(index)

    return [candidates[index] for index in sorted(chosen)]


def number(selected: Sequence[Candidate]) -> tuple[Material, ...]:
    """给入选的事依次编号：S1、S2……"""
    return tuple(
        Material(ref=f"S{position}", story=story) for position, story in enumerate(selected, 1)
    )


# ---------------------------------------------------------------- 概况


def summarize(
    candidates: Sequence[Candidate],
    selected: Sequence[Candidate],
    *,
    period: Period,
    feeds: int,
    snapshots: int,
    entries: int,
) -> WindowStats:
    """算出这一期的概况。"""
    names: dict[str, tuple[str, str]] = {}
    stories: Counter[str] = Counter()
    for candidate in candidates:
        for slug in {appearance.source_slug for appearance in candidate.appearances}:
            stories[slug] += 1
        for appearance in candidate.appearances:
            names.setdefault(appearance.source_slug, (appearance.source_name, appearance.category))
    picked: Counter[str] = Counter()
    for candidate in selected:
        for slug in {appearance.source_slug for appearance in candidate.appearances}:
            picked[slug] += 1

    bucket = timedelta(hours=1) if period.kind is EditionKind.DAILY else timedelta(days=1)
    rhythm: Counter[datetime] = Counter()
    carried = 0
    for candidate in candidates:
        # 取材时把「最早在榜」截在档期的起点上，所以正好等于起点的，是从上一期延续下来的。
        # 把它们算进第一个桶，会让每一期都像是在零点爆发了一次。
        if candidate.first_seen_at <= period.start:
            carried += 1
            continue
        # 桶从档期的起点量起，所以周报的每一格正好是当地的一天
        offset = (candidate.first_seen_at - period.start) // bucket
        rhythm[period.start + offset * bucket] += 1

    return WindowStats(
        feeds=feeds,
        sources=len(names),
        snapshots=snapshots,
        entries=entries,
        stories=len(candidates),
        multi_source=sum(1 for candidate in candidates if candidate.sources > 1),
        selected=len(selected),
        by_source=tuple(
            SourceTally(
                source_slug=slug,
                source_name=names[slug][0],
                category=names[slug][1],
                stories=count,
                selected=picked[slug],
            )
            # 件数相同的按名字排，保证同样的输入总得到同样的顺序
            for slug, count in sorted(stories.items(), key=lambda pair: (-pair[1], pair[0]))
        ),
        rhythm=tuple(sorted(rhythm.items())),
        bucket_seconds=int(bucket.total_seconds()),
        carried=carried,
    )
