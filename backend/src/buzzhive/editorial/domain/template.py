"""模板撰稿：不用模型，按固定句式把素材拼成一份稿件（纯逻辑）。

两个用处：没有配置模型时，「解读」仍然能用；模型调不通或输出不合格时，用它兜底。
它写不出归纳和分析，只把「哪些事最热、各在哪些平台」如实列出来，
所以页面上会标明这是规则生成的简版。产出同样要过校对：每句话都带素材编号。
"""

import re
from collections.abc import Sequence

from buzzhive.editorial.domain.draft import Draft, Section
from buzzhive.editorial.domain.material import Dossier, Material
from buzzhive.editorial.domain.period import EditionKind
from buzzhive.editorial.domain.projects import project_draft
from buzzhive.editorial.domain.scope import ScopeKind

CATEGORY_LABELS = {"general": "综合热点", "tech": "技术社区", "finance": "金融市场"}
_HEADLINE_MAX = 30
_PER_SECTION = 4

_CJK = "\u4e00-\u9fff"
_CJK_THEN_LATIN = re.compile(f"([{_CJK}])([A-Za-z0-9])")
_LATIN_THEN_CJK = re.compile(f"([A-Za-z0-9%])([{_CJK}])")


def compose_template(dossier: Dossier) -> Draft:
    if dossier.scope.is_project_guide:
        return project_draft(dossier, {})
    materials = dossier.materials
    top = materials[0]
    span = "这一天" if dossier.period.kind is EditionKind.DAILY else "这一周"
    stats = dossier.stats

    overview = f"{span}{dossier.scope_label}各榜单上共出现 {stats.stories} 件事"
    if stats.multi_source > 0:  # 只有一个平台的范围里不会有跨平台的事，不必说「其中 0 件」
        overview += f"，其中 {stats.multi_source} 件在不止一个平台出现过"
    lead = f"{overview}。综合得分最高的是{_quote(top.story.title, 40)}，{_where(top)}[{top.ref}]。"
    return Draft(
        headline=_clip(top.story.title, _HEADLINE_MAX),
        lead=_spaced(lead),
        highlights=tuple(
            _spaced(f"{_quote(material.story.title, 44)}{_where(material)}[{material.ref}]")
            for material in materials[:5]
        ),
        sections=tuple(_sections(dossier)),
        watch=(),
    )


_TIERS = ("排在最前面的", "紧随其后的", "同样上了榜的")


def _sections(dossier: Dossier) -> list[Section]:
    """全网按领域分栏，领域按平台分栏；只分得出一栏时（单个平台，或只有一个平台有数据）按名次分段。

    校对要求素材不少于 8 件时至少有两栏，模板的产出也要过这一关。
    """
    groups: dict[str, list[Material]] = {}
    for material in dossier.materials:
        lead = material.story.lead
        if dossier.scope.kind is ScopeKind.ALL:
            name = CATEGORY_LABELS.get(lead.category, lead.category)
        elif dossier.scope.kind is ScopeKind.CATEGORY:
            name = lead.source_name
        else:
            name = "榜单前列"
        groups.setdefault(name, []).append(material)

    if len(groups) == 1 and len(dossier.materials) > _PER_SECTION:
        ranked = list(dossier.materials)
        groups = {
            title: ranked[index * _PER_SECTION : (index + 1) * _PER_SECTION]
            for index, title in enumerate(_TIERS)
            if ranked[index * _PER_SECTION :]
        }

    sections: list[Section] = []
    for name, members in list(groups.items())[:6]:
        picked = members[:_PER_SECTION]
        sections.append(
            Section(
                title=name,
                kicker=f"按综合得分排在前面的 {len(picked)} 件事",
                paragraphs=tuple(_sentences(picked)),
            )
        )
    return sections


def _sentences(materials: Sequence[Material]) -> list[str]:
    """每两件事一段，免得一段太长。"""
    lines = [
        f"{_quote(material.story.title, 48)}{_where(material)}[{material.ref}]。"
        for material in materials
    ]
    return [_spaced("".join(lines[index : index + 2])) for index in range(0, len(lines), 2)]


def _where(material: Material) -> str:
    """这件事在哪儿、排到过第几：出现在微博、知乎等 3 个平台，最高排到微博第 1 名。"""
    story = material.story
    lead = story.lead
    names = list(dict.fromkeys(appearance.source_name for appearance in story.appearances))
    if len(names) > 1:
        shown = "、".join(names[:3]) + (f"等 {len(names)} 个平台" if len(names) > 3 else "")
        place = f"出现在{shown}"
    else:
        place = f"出现在{lead.source_name}"
    if lead.best_rank is not None:
        owner = lead.source_name if len(names) > 1 else ""
        return f"{place}，最高排到{owner}第 {lead.best_rank} 名"
    return place


def _quote(title: str, limit: int) -> str:
    """把标题放进直角引号里；标题自己带的直角引号换成双层的，免得叠成「「…」」。"""
    inner = _clip(title, limit).replace("「", "『").replace("」", "』")
    return f"「{inner}」"


def _spaced(text: str) -> str:
    """汉字与西文、数字之间补一个空格：出现在Hacker News → 出现在 Hacker News。"""
    return _LATIN_THEN_CJK.sub(r"\1 \2", _CJK_THEN_LATIN.sub(r"\1 \2", text))


def _clip(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"
