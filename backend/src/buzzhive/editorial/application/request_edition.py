"""用例：请求生成、领取任务、浏览报架。"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from buzzhive.editorial.application.ports import (
    EditionBrief,
    EditionQuery,
    EditorialUowFactory,
    StorySource,
)
from buzzhive.editorial.domain.edition import Edition, EditionStatus
from buzzhive.editorial.domain.errors import RequestRefused
from buzzhive.editorial.domain.period import EditionKind, Period
from buzzhive.editorial.domain.scope import Scope, ScopeInfo
from buzzhive.shared.clock import Clock
from buzzhive.shared.ids import new_id

log = logging.getLogger(__name__)


class RequestEdition:
    """登记一版待生成的解读。真正的生成由执行器在后台完成。

    解读只在读者要的时候才生成，这是唯一的入口：系统不会自己定时去调模型。
    同一期已经有一版在排队或生成中时，直接返回那一版：重复点击不会重复花钱。
    """

    def __init__(
        self,
        *,
        uow_factory: EditorialUowFactory,
        stories: StorySource,
        clock: Clock,
        tz: ZoneInfo,
        daily_limit: int,
    ) -> None:
        self._uow_factory = uow_factory
        self._stories = stories
        self._clock = clock
        self._tz = tz
        self._daily_limit = daily_limit

    async def execute(self, *, scope_key: str, kind: EditionKind, period_key: str) -> Edition:
        now = self._clock.now()
        info = await resolve_scope(self._stories, scope_key)
        period = resolve_period(kind, period_key, self._tz)
        if period.start > now:
            raise RequestRefused("invalid", "这一期还没有开始")
        (entries,) = await self._stories.coverage(
            info.scope, kind, [(period.start, period.cutoff(now))]
        )
        if entries == 0:
            raise RequestRefused("no_data", "这段时间没有采集到任何内容，写不出解读")

        async with self._uow_factory() as uow:
            # 同一期的并发请求在这里排队，修订号因此不会撞
            await uow.editions.lock(info.scope.key, kind, period.key)
            active = await uow.editions.find_active(info.scope.key, kind, period.key)
            if active is not None:
                return active
            recent = await uow.editions.count_requested_since(now - timedelta(days=1))
            if recent >= self._daily_limit:
                raise RequestRefused(
                    "limit", f"过去 24 小时已经生成了 {recent} 版，达到上限，请稍后再试"
                )
            edition = Edition.request(
                id=new_id(),
                scope=info.scope,
                scope_label=info.label,
                period=period,
                revision=await uow.editions.last_revision(info.scope.key, kind, period.key) + 1,
                now=now,
            )
            await uow.editions.add(edition)
            await uow.commit()
        return edition


class ClaimEdition:
    """执行器的「取任务」一步：领取一版排队中的解读，带上租期。"""

    def __init__(self, *, uow_factory: EditorialUowFactory, clock: Clock, lease: timedelta) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._lease = lease

    async def execute(self) -> Edition | None:
        while True:
            async with self._uow_factory() as uow:
                now = self._clock.now()
                edition = await uow.editions.claim_next(now)
                if edition is None:
                    return None
                edition.claim(now, self._lease)
                await uow.editions.save(edition)
                await uow.commit()
            if edition.status is EditionStatus.RUNNING:
                return edition
            # 领取次数已经用完，上面把它判为失败了；接着看下一条
            log.warning("解读 id=%s 多次尝试仍未完成，判为失败", edition.id)


# ---------------------------------------------------------------- 报架


@dataclass(frozen=True, slots=True)
class Slot:
    """报架上的一格：一个档期，那段时间有多少数据，有没有生成过解读。"""

    period: Period
    entries: int  # 那段时间在榜的条目数；0 表示没有数据
    closed: bool  # 档期是否已经结束
    edition: EditionBrief | None  # 最新的一版


@dataclass(frozen=True, slots=True)
class Shelf:
    scope: ScopeInfo
    daily: list[Slot]  # 由远到近
    weekly: list[Slot]


class BrowseShelf:
    """某个范围最近的各期：哪些天、哪些周有数据，哪些已经有解读。"""

    def __init__(
        self, *, stories: StorySource, queries: EditionQuery, clock: Clock, tz: ZoneInfo
    ) -> None:
        self._stories = stories
        self._queries = queries
        self._clock = clock
        self._tz = tz

    async def execute(self, scope_key: str, *, days: int = 14, weeks: int = 6) -> Shelf:
        info = await resolve_scope(self._stories, scope_key)
        now = self._clock.now()
        return Shelf(
            scope=info,
            daily=await self._slots(info, EditionKind.DAILY, days, now),
            weekly=await self._slots(info, EditionKind.WEEKLY, weeks, now),
        )

    async def _slots(
        self, info: ScopeInfo, kind: EditionKind, count: int, now: datetime
    ) -> list[Slot]:
        periods = [Period.containing(kind, now, self._tz)]
        while len(periods) < count:
            periods.append(periods[-1].previous(self._tz))
        periods.reverse()
        entries = await self._stories.coverage(
            info.scope, kind, [(period.start, period.cutoff(now)) for period in periods]
        )
        editions = await self._queries.latest(
            info.scope.key, kind, [period.key for period in periods]
        )
        return [
            Slot(
                period=period,
                entries=count_,
                closed=period.closed(now),
                edition=editions.get(period.key),
            )
            for period, count_ in zip(periods, entries, strict=True)
        ]


# ---------------------------------------------------------------- 共用


async def resolve_scope(stories: StorySource, scope_key: str) -> ScopeInfo:
    """把范围的键换成范围本身，并确认它确实存在。"""
    try:
        scope = Scope.parse(scope_key)
    except ValueError as exc:
        raise RequestRefused("invalid", str(exc)) from exc
    for info in await stories.scopes():
        if info.scope == scope:
            return info
    raise RequestRefused("invalid", f"没有这个范围：{scope_key}")


def resolve_period(kind: EditionKind, period_key: str, tz: ZoneInfo) -> Period:
    try:
        return Period.parse(kind, period_key, tz)
    except ValueError as exc:
        raise RequestRefused("invalid", str(exc)) from exc
