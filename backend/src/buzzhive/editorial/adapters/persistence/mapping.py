"""刊期记录与 JSONB 文档的双向转换。"""

from collections.abc import Mapping
from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Row

from buzzhive.editorial.application.ports import EditionBrief
from buzzhive.editorial.domain.draft import Draft, Section
from buzzhive.editorial.domain.edition import (
    Edition,
    EditionStatus,
    ReportInfo,
    Usage,
    Writer,
)
from buzzhive.editorial.domain.material import (
    Appearance,
    Candidate,
    Material,
    SourceTally,
    WindowStats,
)
from buzzhive.editorial.domain.period import EditionKind, Period
from buzzhive.editorial.domain.scope import Scope


def to_brief(row: Row[*tuple[Any, ...]]) -> EditionBrief:
    return EditionBrief(
        id=row.id,
        scope_key=row.scope,
        scope_label=row.scope_label,
        kind=EditionKind(row.kind),
        period_key=row.period_key,
        revision=row.revision,
        status=row.status,
        final=row.final,
        headline=row.headline,
        lead=row.lead,
        writer=row.writer,
        model=row.model,
        report=None if row.report is None else ReportInfo(**row.report),
        requested_at=row.requested_at,
        finished_at=row.finished_at,
    )


def to_row(edition: Edition) -> dict[str, Any]:
    period = edition.period
    return {
        "id": edition.id,
        "scope": edition.scope.key,
        "scope_label": edition.scope_label,
        "kind": period.kind.value,
        "period_key": period.key,
        "period_start": period.start,
        "period_end": period.end,
        "revision": edition.revision,
        "status": edition.status.value,
        "requested_at": edition.requested_at,
        "attempts": edition.attempts,
        "lease_until": edition.lease_until,
        "started_at": edition.started_at,
        "finished_at": edition.finished_at,
        "cutoff": edition.cutoff,
        "final": edition.final,
        "content": None if edition.draft is None else _draft_to_json(edition.draft),
        "materials": [_material_to_json(material) for material in edition.materials] or None,
        "stats": None if edition.stats is None else _stats_to_json(edition.stats),
        "report": None if edition.report is None else _report_to_json(edition.report),
        "writer": None if edition.writer is None else edition.writer.value,
        "model": edition.model,
        "prompt_version": edition.prompt_version,
        "usage": None if edition.usage is None else _usage_to_json(edition.usage),
        "notes": list(edition.notes),
        "error": edition.error,
    }


def to_edition(row: Row[Any]) -> Edition:
    kind = EditionKind(row.kind)
    return Edition(
        id=row.id,
        scope=Scope.parse(row.scope),
        scope_label=row.scope_label,
        period=_period(kind, row.period_key, row.period_start, row.period_end),
        revision=row.revision,
        requested_at=row.requested_at,
        status=EditionStatus(row.status),
        attempts=row.attempts,
        lease_until=row.lease_until,
        started_at=row.started_at,
        finished_at=row.finished_at,
        cutoff=row.cutoff,
        final=row.final,
        draft=None if row.content is None else _draft_from_json(row.content),
        materials=tuple(_material_from_json(item) for item in row.materials or ()),
        stats=None if row.stats is None else _stats_from_json(row.stats),
        report=None if row.report is None else ReportInfo(**row.report),
        writer=None if row.writer is None else Writer(row.writer),
        model=row.model,
        prompt_version=row.prompt_version,
        usage=None if row.usage is None else Usage(**row.usage),
        notes=tuple(row.notes or ()),
        error=row.error,
    )


def _period(kind: EditionKind, key: str, start: datetime, end: datetime) -> Period:
    """从键还原当地日期。窗口的起止用库里存的，不依赖当前配置的时区。"""
    if kind is EditionKind.DAILY:
        first = last = date.fromisoformat(key)
    else:
        year, week = key.split("-W")
        first = date.fromisocalendar(int(year), int(week), 1)
        last = first + timedelta(days=6)
    return Period(kind=kind, key=key, first_day=first, last_day=last, start=start, end=end)


def _draft_to_json(draft: Draft) -> dict[str, Any]:
    return {
        "headline": draft.headline,
        "lead": draft.lead,
        "highlights": list(draft.highlights),
        "sections": [
            {
                "title": section.title,
                "kicker": section.kicker,
                "paragraphs": list(section.paragraphs),
            }
            for section in draft.sections
        ],
        "watch": list(draft.watch),
    }


def _draft_from_json(data: Mapping[str, Any]) -> Draft:
    return Draft(
        headline=data["headline"],
        lead=data["lead"],
        highlights=tuple(data["highlights"]),
        sections=tuple(
            Section(
                title=section["title"],
                kicker=section["kicker"],
                paragraphs=tuple(section["paragraphs"]),
            )
            for section in data["sections"]
        ),
        watch=tuple(data["watch"]),
    )


def _material_to_json(material: Material) -> dict[str, Any]:
    story = material.story
    return {
        "ref": material.ref,
        "readme": material.readme,
        "id": str(story.id),
        "heat": story.heat,
        "score": story.score,
        "sources": story.sources,
        "hours": story.hours,
        "first_seen_at": story.first_seen_at.isoformat(),
        "last_seen_at": story.last_seen_at.isoformat(),
        "daily_peaks": [[at.isoformat(), peak] for at, peak in story.daily_peaks],
        "appearances": [
            {
                "source_slug": item.source_slug,
                "source_name": item.source_name,
                "feed_slug": item.feed_slug,
                "feed_name": item.feed_name,
                "feed_kind": item.feed_kind,
                "category": item.category,
                "item_id": str(item.item_id),
                "title": item.title,
                "url": item.url,
                "excerpt": item.excerpt,
                "best_rank": item.best_rank,
                "hours": item.hours,
                "label": item.label,
                "heat": item.heat,
                "heat_label": item.heat_label,
                "language": item.language,
                "published_at": None
                if item.published_at is None
                else item.published_at.isoformat(),
            }
            for item in story.appearances
        ],
    }


def _material_from_json(data: Mapping[str, Any]) -> Material:
    return Material(
        ref=data["ref"],
        readme=data.get("readme"),
        story=Candidate(
            id=UUID(data["id"]),
            heat=data["heat"],
            score=data["score"],
            sources=data["sources"],
            hours=data["hours"],
            first_seen_at=datetime.fromisoformat(data["first_seen_at"]),
            last_seen_at=datetime.fromisoformat(data["last_seen_at"]),
            daily_peaks=tuple(
                (datetime.fromisoformat(at), peak) for at, peak in data.get("daily_peaks", ())
            ),
            appearances=tuple(
                Appearance(
                    source_slug=item["source_slug"],
                    source_name=item["source_name"],
                    feed_slug=item["feed_slug"],
                    feed_name=item["feed_name"],
                    feed_kind=item["feed_kind"],
                    category=item["category"],
                    item_id=UUID(item["item_id"]),
                    title=item["title"],
                    url=item["url"],
                    excerpt=item["excerpt"],
                    best_rank=item["best_rank"],
                    hours=item["hours"],
                    label=item["label"],
                    heat=item["heat"],
                    heat_label=item["heat_label"],
                    language=item.get("language"),
                    published_at=(
                        None
                        if item["published_at"] is None
                        else datetime.fromisoformat(item["published_at"])
                    ),
                )
                for item in data["appearances"]
            ),
        ),
    )


def _stats_to_json(stats: WindowStats) -> dict[str, Any]:
    return {
        "feeds": stats.feeds,
        "sources": stats.sources,
        "snapshots": stats.snapshots,
        "entries": stats.entries,
        "stories": stats.stories,
        "multi_source": stats.multi_source,
        "selected": stats.selected,
        "by_source": [
            {
                "source_slug": tally.source_slug,
                "source_name": tally.source_name,
                "category": tally.category,
                "stories": tally.stories,
                "selected": tally.selected,
            }
            for tally in stats.by_source
        ],
        "rhythm": [[at.isoformat(), count] for at, count in stats.rhythm],
        "bucket_seconds": stats.bucket_seconds,
        "carried": stats.carried,
    }


def _stats_from_json(data: Mapping[str, Any]) -> WindowStats:
    return WindowStats(
        feeds=data["feeds"],
        sources=data["sources"],
        snapshots=data["snapshots"],
        entries=data["entries"],
        stories=data["stories"],
        multi_source=data["multi_source"],
        selected=data["selected"],
        by_source=tuple(SourceTally(**tally) for tally in data["by_source"]),
        rhythm=tuple((datetime.fromisoformat(at), count) for at, count in data["rhythm"]),
        bucket_seconds=data["bucket_seconds"],
        carried=data.get("carried", 0),
    )


def _report_to_json(report: ReportInfo) -> dict[str, Any]:
    return {"pages": report.pages, "size": report.size, "layout": report.layout}


def _usage_to_json(usage: Usage) -> dict[str, int]:
    return {
        "calls": usage.calls,
        "prompt_tokens": usage.prompt_tokens,
        "completion_tokens": usage.completion_tokens,
        "duration_ms": usage.duration_ms,
    }
