"""GitHub 项目导读：规则固定仓库和榜单事实，模型只解释每个项目的用途。"""

import re
from collections.abc import Mapping
from dataclasses import dataclass

from buzzhive.editorial.domain.draft import (
    Draft,
    Problem,
    Review,
    Section,
    Severity,
    citations,
    normalize_citations,
    numbers,
    strip_citations,
)
from buzzhive.editorial.domain.material import Appearance, Dossier, Material
from buzzhive.editorial.domain.period import EditionKind


def board_name(kind: EditionKind) -> str:
    return "日榜" if kind is EditionKind.DAILY else "周榜"


def project_headline(dossier: Dossier) -> str:
    return f"{board_name(dossier.period.kind)}精选：{len(dossier.materials)} 个热门项目"


def project_facts(item: Appearance, kind: EditionKind) -> str:
    parts: list[str] = []
    if item.language:
        parts.append(item.language)
    if item.best_rank is not None:
        parts.append(f"{board_name(kind)}最高第 {item.best_rank} 名")
    # 同一仓库的日榜和周榜共用条目。这里只用相应榜单在档期内的快照峰值。
    if item.heat is not None:
        parts.append(f"新增 Star 峰值 {item.heat:,.0f}")
    return " · ".join(parts)


def _original(material: Material) -> str:
    excerpt = strip_citations(material.story.lead.excerpt or "")
    if excerpt:
        return f"仓库简介原文：{excerpt}"
    if material.readme:
        return "README 摘录：" + strip_citations(material.readme.splitlines()[0])[:180]
    return "榜单未提供仓库简介，无法确认具体用途。"


def _cited(text: str, ref: str) -> str:
    # 标点放在引用之后，版面会把末字、编号和句号一起排，避免句号独占一行。
    if text.endswith(("。", "！", "？")):
        return f"{text[:-1]}[{ref}]{text[-1]}"
    return f"{text}[{ref}]"


@dataclass(frozen=True, slots=True)
class ProjectNote:
    title: str
    purpose: str
    example: str = ""
    caveat: str = ""


def _section(material: Material, kind: EditionKind, note: ProjectNote | None) -> Section:
    paragraphs = [note.purpose if note else _original(material)]
    if note and note.example:
        paragraphs.append("场景：" + note.example)
    if note and note.caveat:
        paragraphs.append("留意：" + note.caveat)
    return Section(
        title=material.story.title,
        kicker=note.title if note and note.title else project_facts(material.story.lead, kind),
        paragraphs=tuple(_cited(text, material.ref) for text in paragraphs),
    )


def project_draft(
    dossier: Dossier,
    notes: Mapping[str, ProjectNote],
    *,
    headline: str = "",
    lead: str = "",
    highlights: tuple[str, ...] = (),
) -> Draft:
    kind = dossier.period.kind
    top = dossier.materials[0]
    return Draft(
        headline=headline or project_headline(dossier),
        lead=lead
        or (
            f"本期从 GitHub Trending {board_name(kind)}收录的 {dossier.stats.stories} 个仓库中，"
            f"按位次和在榜时长综合排序，{top.story.title} 排在首位[{top.ref}]。"
        ),
        highlights=highlights,
        sections=tuple(_section(m, kind, notes.get(m.ref)) for m in dossier.materials),
        watch=(),
    )


def _clean(value: object) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def _acceptable(text: str, limit: int, evidence: str) -> bool:
    return bool(
        len(text) <= limit
        and re.search(r"[\u4e00-\u9fff]", text)
        and not citations(text)
        and not re.search(r"https?://|```", text)
        and numbers(text) <= numbers(evidence)
    )


def review_projects(raw: object, dossier: Dossier) -> Review:
    """逐仓库核对。部分可用时保留已写好的说明，缺漏处用原文，仍可带着提醒重写。"""
    if not isinstance(raw, dict) or not isinstance(projects := raw.get("projects"), dict):
        return Review(None, (Problem(Severity.ERROR, "projects", "请按素材编号逐项给出用途"),))

    notes: dict[str, ProjectNote] = {}
    evidence: dict[str, str] = {}
    problems: list[Problem] = []

    def warn(path: str, message: str) -> None:
        problems.append(Problem(Severity.WARNING, path, message))

    for material in dossier.materials:
        ref, item = material.ref, material.story.lead
        source = f"{item.excerpt or ''} {material.readme or ''}".strip()
        if not source:
            continue
        path = f"projects.{ref}"
        value = projects.get(ref)
        if ref in projects and value is None:
            continue
        fields = value if isinstance(value, dict) else {"purpose": value}
        purpose = _clean(fields.get("purpose"))
        if not _acceptable(purpose, 160, source):
            warn(path, "请依据本仓库材料写中文用途，不带引用、链接或没有出处的数字")
            continue
        extras: dict[str, str] = {}
        for field, limit in (("title", 22), ("example", 90), ("caveat", 75)):
            text = _clean(fields.get(field))
            if text and _acceptable(text, limit, source) and text != purpose:
                extras[field] = text
            elif text or (field == "title" and isinstance(value, dict)):
                warn(f"{path}.{field}", f"请依据本项目材料单独写，不超过 {limit} 字")
        notes[ref] = ProjectNote(
            extras.get("title", ""), purpose, extras.get("example", ""), extras.get("caveat", "")
        )
        evidence[ref] = f"{item.title} {source}"

    purposes = [note.purpose for note in notes.values()]
    for ref, note in list(notes.items()):
        if purposes.count(note.purpose) > 1:
            del notes[ref]
            warn(f"projects.{ref}", "与其他项目说明重复")

    if not notes and problems:
        error = Problem(Severity.ERROR, "projects", "没有可用的项目说明，请逐项依据简介解读")
        return Review(None, (error, *problems))

    def checked(value: object, path: str, limit: int) -> str:
        text = normalize_citations(_clean(value))
        if not text:
            return ""
        refs = citations(text)
        if refs and all(ref in notes for ref in refs):
            facts = " ".join(evidence[ref] for ref in refs)
            if _acceptable(strip_citations(text), limit, facts):
                return text
        warn(path, "请标明相关仓库的编号，只用所引项目中有依据的内容")
        return ""

    lead = checked(raw.get("lead"), "lead", 130)
    headline = _clean(raw.get("headline"))
    if not lead or not _acceptable(headline, 26, " ".join(evidence[r] for r in citations(lead))):
        headline = ""
    choices = raw.get("highlights")
    highlights = tuple(
        line
        for i, value in enumerate(choices[:2] if isinstance(choices, list) else [])
        if (line := checked(value, f"highlights[{i}]", 82)) and line != lead
    )
    draft = project_draft(dossier, notes, headline=headline, lead=lead, highlights=highlights)
    return Review(draft, tuple(problems))
