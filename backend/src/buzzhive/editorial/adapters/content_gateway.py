"""素材的来源：内容上下文门面之上的防腐层。

编辑上下文不认识内容上下文的模型。这里把门面给出的「窗口内的事件」翻译成编辑上下文
自己的「候选」，内容上下文的字段怎么变，影响都停在这个文件里。
只导入内容上下文的门面（设计文档 4.4 节规则 3）。
"""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from buzzhive.content.facade import (
    FeedInfo,
    ListWindowStories,
    WindowMember,
    WindowQuery,
    WindowStory,
)
from buzzhive.editorial.application.ports import Harvest
from buzzhive.editorial.domain.material import Appearance, Candidate
from buzzhive.editorial.domain.period import EditionKind, Period
from buzzhive.editorial.domain.scope import Scope, ScopeInfo, ScopeKind

CATEGORY_LABELS = {"general": "综合", "tech": "技术", "finance": "金融"}

# 平台给条目打的标记。认不出的英文代号不要，免得把平台的内部代号写进稿子。
_LABELS = {
    "沸": "沸",
    "爆": "爆",
    "热": "热",
    "hot": "热",
    "新": "新",
    "new": "新",
    "refuteRumors": "辟谣",
    "recentProgress": "进展",
    "interpretation": "解读",
}


class ContentStorySource:
    def __init__(self, stories: ListWindowStories, windows: WindowQuery, tz: ZoneInfo) -> None:
        self._stories = stories
        self._windows = windows
        self._tz = tz

    async def scopes(self) -> list[ScopeInfo]:
        feeds = await self._windows.feeds()
        sources: dict[str, FeedInfo] = {}
        for feed in feeds:
            sources.setdefault(feed.source_slug, feed)
        categories = list(dict.fromkeys(feed.category for feed in sources.values()))
        return [
            ScopeInfo(scope=Scope.all(), label="全网", category=None, sources=len(sources)),
            *(
                ScopeInfo(
                    scope=Scope(ScopeKind.CATEGORY, category),
                    label=CATEGORY_LABELS.get(category, category),
                    category=category,
                    sources=sum(1 for feed in sources.values() if feed.category == category),
                )
                for category in categories
            ),
            *(
                ScopeInfo(
                    scope=Scope(ScopeKind.SOURCE, slug),
                    label=feed.source_name,
                    category=feed.category,
                    sources=1,
                )
                for slug, feed in sources.items()
            ),
        ]

    async def harvest(self, scope: Scope, period: Period, cutoff: datetime) -> Harvest:
        digest = await self._stories.execute(
            start=period.start,
            end=cutoff,
            category=scope.category,
            source=scope.source,
            day_bounds=(period.start, *(day.end for day in period.days(self._tz))),
        )
        return Harvest(
            feeds=len(digest.feeds),
            snapshots=digest.snapshots,
            entries=digest.entries,
            candidates=[_candidate(story) for story in digest.stories],
        )

    async def coverage(
        self, scope: Scope, kind: EditionKind, windows: Sequence[tuple[datetime, datetime]]
    ) -> list[int]:
        return await self._windows.coverage(
            windows, category=scope.category, source=scope.source, cadence=kind.value
        )


def _candidate(story: WindowStory) -> Candidate:
    return Candidate(
        id=story.id,
        heat=story.heat,
        score=story.window_score,
        sources=story.sources,
        hours=round(story.hours, 2),
        first_seen_at=story.first_seen_at,
        last_seen_at=story.last_seen_at,
        daily_peaks=story.daily_peaks,
        appearances=tuple(_appearance(member) for member in story.members),
    )


def _appearance(member: WindowMember) -> Appearance:
    entry = member.entry
    feed = entry.feed
    language = entry.extra.get("language") if feed.source_slug == "github" else None
    return Appearance(
        source_slug=feed.source_slug,
        source_name=feed.source_name,
        feed_slug=feed.slug,
        feed_name=feed.name,
        feed_kind=feed.kind,
        category=feed.category,
        item_id=entry.item_id,
        title=entry.title,
        url=entry.url,
        excerpt=entry.excerpt,
        best_rank=entry.best_rank,
        hours=round(member.hours, 2),
        label=_label(entry.extra),
        heat=entry.peak_heat,
        heat_label=feed.heat_label,
        published_at=entry.published_at,
        language=language.strip() if isinstance(language, str) and language.strip() else None,
    )


def _label(extra: Mapping[str, Any]) -> str | None:
    """平台自己给条目打的标记：微博的「沸」「热」，头条的「辟谣」，快讯的「重要」。"""
    if extra.get("important") is True:
        return "重要"
    label = extra.get("label")
    if isinstance(label, str):
        key = label.strip()
        if key in _LABELS:
            return _LABELS[key]
        if key and not (key[0].isascii() and key[0].isalpha()):
            return key
    reason = extra.get("reason")
    if isinstance(reason, str) and reason.strip():
        return reason.strip()
    return None
