"""组装解读的 HTTP 表示，保留素材编号、文件地址与历史版本。"""

from uuid import UUID

from buzzhive.editorial.application.ports import EditionBrief, EditionQuery, ProgressSnapshot
from buzzhive.editorial.application.request_edition import Slot
from buzzhive.editorial.domain.draft import Draft
from buzzhive.editorial.domain.edition import Edition, ReportInfo
from buzzhive.editorial.domain.material import Material, WindowStats
from buzzhive.editorial.domain.period import Period
from buzzhive.editorial.domain.scope import ScopeInfo
from buzzhive.entrypoints.http.edition_models import (
    AppearanceOut,
    ContentOut,
    EditionBriefOut,
    EditionOut,
    MaterialOut,
    PeriodOut,
    PreviewOut,
    ProgressOut,
    ReportOut,
    RhythmPointOut,
    ScopeOut,
    SectionOut,
    SlotOut,
    SourceTallyOut,
    StatsOut,
    UsageOut,
)


def scope_out(info: ScopeInfo) -> ScopeOut:
    return ScopeOut(
        key=info.scope.key,
        kind=info.scope.kind.value,
        value=info.scope.value,
        label=info.label,
        category=info.category,
        sources=info.sources,
    )


def period_out(period: Period) -> PeriodOut:
    return PeriodOut(
        kind=period.kind,
        key=period.key,
        label=period.label,
        first_day=period.first_day,
        last_day=period.last_day,
        start=period.start,
        end=period.end,
    )


def report_out(edition_id: UUID, info: ReportInfo | None) -> ReportOut | None:
    if info is None:
        return None
    base = f"/api/v1/editions/{edition_id}"
    return ReportOut(
        pages=info.pages,
        size=info.size,
        url=f"{base}/report.pdf",
        download_url=f"{base}/report.pdf?download=1",
        cover_url=f"{base}/cover.png",
    )


def brief_out(brief: EditionBrief) -> EditionBriefOut:
    return EditionBriefOut(
        id=brief.id,
        scope_key=brief.scope_key,
        scope_label=brief.scope_label,
        kind=brief.kind,
        period_key=brief.period_key,
        revision=brief.revision,
        status=brief.status,
        final=brief.final,
        headline=brief.headline,
        lead=brief.lead,
        writer=brief.writer,
        model=brief.model,
        report=report_out(brief.id, brief.report),
        requested_at=brief.requested_at,
        finished_at=brief.finished_at,
    )


def content_out(draft: Draft) -> ContentOut:
    return ContentOut(
        headline=draft.headline,
        lead=draft.lead,
        highlights=list(draft.highlights),
        sections=[
            SectionOut(
                title=section.title,
                kicker=section.kicker,
                paragraphs=list(section.paragraphs),
                refs=section.refs,
            )
            for section in draft.sections
        ],
        watch=list(draft.watch),
        refs=draft.refs,
    )


def material_out(material: Material) -> MaterialOut:
    story = material.story
    return MaterialOut(
        ref=material.ref,
        title=story.title,
        heat=story.heat,
        sources=story.sources,
        hours=story.hours,
        first_seen_at=story.first_seen_at,
        last_seen_at=story.last_seen_at,
        appearances=[
            AppearanceOut.model_validate(item, from_attributes=True) for item in story.appearances
        ],
    )


def stats_out(stats: WindowStats) -> StatsOut:
    return StatsOut(
        feeds=stats.feeds,
        sources=stats.sources,
        snapshots=stats.snapshots,
        entries=stats.entries,
        stories=stats.stories,
        multi_source=stats.multi_source,
        selected=stats.selected,
        by_source=[
            SourceTallyOut.model_validate(tally, from_attributes=True) for tally in stats.by_source
        ],
        rhythm=[RhythmPointOut(at=at, stories=count) for at, count in stats.rhythm],
        bucket_seconds=stats.bucket_seconds,
        carried=stats.carried,
    )


def progress_out(snapshot: ProgressSnapshot) -> ProgressOut:
    progress = snapshot.progress
    preview = progress.get("preview")
    return ProgressOut(
        status=snapshot.status,
        stage=snapshot.stage,
        seq=snapshot.seq,
        steps=progress.get("steps") or {},
        preview=None if preview is None else PreviewOut.model_validate(preview),
        note=progress.get("note"),
        elapsed_ms=progress.get("elapsed_ms"),
        error=snapshot.error,
    )


def slot_out(slot: Slot) -> SlotOut:
    return SlotOut(
        period=period_out(slot.period),
        entries=slot.entries,
        closed=slot.closed,
        edition=None if slot.edition is None else brief_out(slot.edition),
    )


async def edition_out(queries: EditionQuery, edition: Edition) -> EditionOut:
    progress = await queries.progress(edition.id) if edition.active else None
    revisions = await queries.revisions(edition.scope.key, edition.period.kind, edition.period.key)
    return EditionOut(
        id=edition.id,
        scope_key=edition.scope.key,
        scope_label=edition.scope_label,
        period=period_out(edition.period),
        revision=edition.revision,
        status=edition.status.value,
        final=edition.final,
        cutoff=edition.cutoff,
        requested_at=edition.requested_at,
        started_at=edition.started_at,
        finished_at=edition.finished_at,
        writer=None if edition.writer is None else edition.writer.value,
        model=edition.model,
        prompt_version=edition.prompt_version,
        usage=(
            None
            if edition.usage is None
            else UsageOut.model_validate(edition.usage, from_attributes=True)
        ),
        notes=list(edition.notes),
        error=edition.error,
        report=report_out(edition.id, edition.report),
        content=None if edition.draft is None else content_out(edition.draft),
        materials=[material_out(material) for material in edition.materials],
        stats=None if edition.stats is None else stats_out(edition.stats),
        progress=None if progress is None else progress_out(progress),
        revisions=[brief_out(brief) for brief in revisions],
    )
