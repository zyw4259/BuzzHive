"""稿件：模型（或模板）写出的文字，以及对它的校对（纯逻辑）。见设计文档 6.5 节。

稿件里只有文字和素材编号。位次、热度、链接都不在稿件里，页面按编号到素材里取。
校对的每一条规则都是纯函数：模型写的每句话必须指回素材，指不回去的不发表。
"""

import json
import re
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, cast

# ---------------------------------------------------------------- 素材编号

# 编号的各种写法：[S1]、[S1,S2]、[S1、S2]、【S1】、[s1]。统一成 [S1][S2]。
_CITATION = re.compile(r"[\[【]\s*([Ss]\d{1,3}(?:\s*[,，、;；\s]\s*[Ss]\d{1,3})*)\s*[\]】]")
_REF = re.compile(r"[Ss](\d{1,3})")
# 写到一半的编号，只会出现在还没写完的文字末尾
_DANGLING = re.compile(r"[\[【][^\]】]{0,12}$")
# 编号前面多余的空白：「……上了热搜 [S1]」→「……上了热搜[S1]」
_SPACE_BEFORE = re.compile(r"\s+(?=\[S\d)")


def normalize_citations(text: str) -> str:
    """把编号的各种写法统一成 [S1][S2]，并去掉编号前多余的空白。"""

    def canonical(match: re.Match[str]) -> str:
        return "".join(f"[S{int(number)}]" for number in _REF.findall(match[1]))

    return _SPACE_BEFORE.sub("", _CITATION.sub(canonical, text)).strip()


def citations(text: str) -> list[str]:
    """文字里出现的素材编号，按出现的先后，不重复。写法要先统一过。"""
    found = (
        f"S{int(number)}" for match in _CITATION.finditer(text) for number in _REF.findall(match[1])
    )
    return list(dict.fromkeys(found))


def strip_citations(text: str) -> str:
    """去掉全部编号，只留文字。"""
    return _SPACE_BEFORE.sub("", _CITATION.sub("", text)).strip()


def trim_dangling(text: str) -> str:
    """去掉末尾写到一半的编号。只用于还在流式输出的半截文字。"""
    return _DANGLING.sub("", text)


# ---------------------------------------------------------------- 稿件


@dataclass(frozen=True, slots=True)
class Section:
    title: str
    kicker: str  # 一句话点题，不带编号
    paragraphs: tuple[str, ...]

    @property
    def refs(self) -> list[str]:
        """这一栏用到的素材，按出现的先后。"""
        return list(
            dict.fromkeys(ref for paragraph in self.paragraphs for ref in citations(paragraph))
        )


@dataclass(frozen=True, slots=True)
class Draft:
    headline: str  # 不带编号
    lead: str
    highlights: tuple[str, ...]
    sections: tuple[Section, ...]
    watch: tuple[str, ...]

    def cited(self) -> Iterator[tuple[str, str]]:
        """必须带编号的每一段文字，连同它在稿件里的位置。"""
        yield "lead", self.lead
        for index, text in enumerate(self.highlights):
            yield f"highlights[{index}]", text
        for s_index, section in enumerate(self.sections):
            for p_index, text in enumerate(section.paragraphs):
                yield f"sections[{s_index}].paragraphs[{p_index}]", text
        for index, text in enumerate(self.watch):
            yield f"watch[{index}]", text

    @property
    def refs(self) -> list[str]:
        """全文用到的素材，按出现的先后。"""
        return list(dict.fromkeys(ref for _, text in self.cited() for ref in citations(text)))


# ---------------------------------------------------------------- 校对


class Severity(StrEnum):
    ERROR = "error"  # 必须改，否则不发表
    WARNING = "warning"  # 让模型改一次；改不掉就照发，记入校对提醒
    NOTE = "note"  # 只记录


@dataclass(frozen=True, slots=True)
class Problem:
    severity: Severity
    path: str  # 问题在稿件里的位置，如 sections[1].paragraphs[0]
    message: str

    def __str__(self) -> str:
        return f"{self.path}：{self.message}" if self.path else self.message


@dataclass(frozen=True, slots=True)
class Review:
    draft: Draft | None  # 没有「必须改」的问题时才有
    problems: tuple[Problem, ...]

    @property
    def errors(self) -> list[Problem]:
        return [problem for problem in self.problems if problem.severity is Severity.ERROR]

    @property
    def warnings(self) -> list[Problem]:
        return [problem for problem in self.problems if problem.severity is Severity.WARNING]

    @property
    def notes(self) -> list[Problem]:
        """只记录、不要求改的问题（长度超出建议范围）。"""
        return [problem for problem in self.problems if problem.severity is Severity.NOTE]


@dataclass(frozen=True, slots=True)
class Limits:
    """条数与长度的范围。素材很少时放宽下限：只有五件事的一期写不出三栏。"""

    highlights: tuple[int, int] = (3, 6)
    sections: tuple[int, int] = (2, 6)
    paragraphs: tuple[int, int] = (1, 4)
    watch: tuple[int, int] = (0, 4)
    # 长度按字数（不含编号）。只有上限是「必须」，建议范围超出只记录。
    headline: tuple[int, int] = (6, 36)
    lead: tuple[int, int] = (40, 240)
    highlight: tuple[int, int] = (10, 90)
    title: tuple[int, int] = (2, 20)
    kicker: tuple[int, int] = (0, 48)
    paragraph: tuple[int, int] = (40, 360)
    hard_ceiling: int = 900  # 任何一段超过这个长度都算错

    @classmethod
    def for_materials(cls, count: int) -> Limits:
        if count >= 8:
            return cls()
        return cls(highlights=(1, 6), sections=(1, 6))


# 两位以上的整数、小数、百分数。前面不能紧挨着字母，免得把 GPT-4o 里的数字也算进来。
_NUMBER = re.compile(r"(?<![A-Za-z\d.])\d[\d,]*(?:\.\d+)?%?")
# 不必核对的数字：一天 24 小时、热度满分 100
_COMMON_NUMBERS = frozenset({"24", "100"})


def numbers(text: str) -> set[str]:
    """文字里的数字，去掉千分位逗号和百分号。"""
    return {match.group().replace(",", "").rstrip("%") for match in _NUMBER.finditer(text)}


def _notable(token: str) -> bool:
    """值得核对的数字：两位以上，或带小数。个位数多半是「3 个平台」这类说法。"""
    return "." in token or len(token) >= 2


def review(
    raw: object, *, refs: Collection[str], facts: str, limits: Limits | None = None
) -> Review:
    """校对一份稿件。

    raw 是模型输出解析后的对象；refs 是这一期全部素材的编号；
    facts 是给模型的全部材料的原文，用来核对数字。
    """
    limits = limits or Limits.for_materials(len(refs))
    draft, problems = _shape(raw, limits)
    if draft is None:
        return Review(draft=None, problems=tuple(problems))

    if citations(draft.headline):
        problems.append(Problem(Severity.ERROR, "headline", "标题里不要带素材编号"))
    for s_index, section in enumerate(draft.sections):
        if citations(section.kicker):
            problems.append(
                Problem(Severity.ERROR, f"sections[{s_index}].kicker", "点题的一句里不要带素材编号")
            )

    known = numbers(facts) | _COMMON_NUMBERS
    for path, text in draft.cited():
        used = citations(text)
        unknown = [ref for ref in used if ref not in refs]
        if unknown:
            problems.append(Problem(Severity.ERROR, path, f"编号 {'、'.join(unknown)} 不在素材里"))
        elif not used:
            problems.append(Problem(Severity.ERROR, path, "没有标注依据的素材编号"))
        unverified = sorted(
            token for token in numbers(strip_citations(text)) - known if _notable(token)
        )
        if unverified:
            problems.append(
                Problem(
                    Severity.WARNING,
                    path,
                    f"数字 {'、'.join(unverified)} 在素材里找不到出处；删掉它，或改用素材里的说法",
                )
            )

    problems.extend(_lengths(draft, limits))
    has_error = any(problem.severity is Severity.ERROR for problem in problems)
    return Review(draft=None if has_error else draft, problems=tuple(problems))


def _shape(raw: object, limits: Limits) -> tuple[Draft | None, list[Problem]]:
    """检查结构并转成稿件。结构不对时返回 None 和问题清单。"""
    problems: list[Problem] = []

    def fail(path: str, message: str) -> None:
        problems.append(Problem(Severity.ERROR, path, message))

    if not isinstance(raw, Mapping):
        fail("", "输出不是一个 JSON 对象")
        return None, problems
    data = cast(Mapping[str, Any], raw)

    def text(value: object, path: str) -> str:
        if not isinstance(value, str) or not value.strip():
            fail(path, "应该是一段非空的文字")
            return ""
        cleaned = normalize_citations(value)
        if len(strip_citations(cleaned)) > limits.hard_ceiling:
            fail(path, f"太长了，不要超过 {limits.hard_ceiling} 字")
        return cleaned

    def texts(value: object, path: str, bounds: tuple[int, int], what: str) -> tuple[str, ...]:
        if not isinstance(value, Sequence) or isinstance(value, str):
            fail(path, "应该是一个数组")
            return ()
        items = cast(Sequence[object], value)
        low, high = bounds
        if not low <= len(items) <= high:
            fail(path, f"{what}应该有 {low} 到 {high} 条，现在是 {len(items)} 条")
        return tuple(text(item, f"{path}[{index}]") for index, item in enumerate(items))

    headline = text(data.get("headline"), "headline")
    lead = text(data.get("lead"), "lead")
    highlights = texts(data.get("highlights"), "highlights", limits.highlights, "要点")
    watch = texts(data.get("watch", []), "watch", limits.watch, "留意事项")

    sections: list[Section] = []
    raw_sections = data.get("sections")
    if not isinstance(raw_sections, Sequence) or isinstance(raw_sections, str):
        fail("sections", "应该是一个数组")
    else:
        entries = cast(Sequence[object], raw_sections)
        low, high = limits.sections
        if not low <= len(entries) <= high:
            fail("sections", f"栏目应该有 {low} 到 {high} 栏，现在是 {len(entries)} 栏")
        for index, entry in enumerate(entries):
            path = f"sections[{index}]"
            if not isinstance(entry, Mapping):
                fail(path, "应该是一个对象")
                continue
            fields = cast(Mapping[str, Any], entry)
            kicker = fields.get("kicker", "")
            sections.append(
                Section(
                    title=text(fields.get("title"), f"{path}.title"),
                    kicker=normalize_citations(kicker) if isinstance(kicker, str) else "",
                    paragraphs=texts(
                        fields.get("paragraphs"), f"{path}.paragraphs", limits.paragraphs, "正文"
                    ),
                )
            )

    if problems:
        return None, problems
    return (
        Draft(
            headline=headline,
            lead=lead,
            highlights=highlights,
            sections=tuple(sections),
            watch=watch,
        ),
        problems,
    )


def _lengths(draft: Draft, limits: Limits) -> list[Problem]:
    notes: list[Problem] = []

    def check(path: str, text: str, bounds: tuple[int, int]) -> None:
        length = len(strip_citations(text))
        low, high = bounds
        if not low <= length <= high:
            notes.append(Problem(Severity.NOTE, path, f"长度 {length} 字，建议 {low} 到 {high} 字"))

    check("headline", draft.headline, limits.headline)
    check("lead", draft.lead, limits.lead)
    for index, text in enumerate(draft.highlights):
        check(f"highlights[{index}]", text, limits.highlight)
    for s_index, section in enumerate(draft.sections):
        check(f"sections[{s_index}].title", section.title, limits.title)
        check(f"sections[{s_index}].kicker", section.kicker, limits.kicker)
        for p_index, text in enumerate(section.paragraphs):
            check(f"sections[{s_index}].paragraphs[{p_index}]", text, limits.paragraph)
    return notes


def salvage(raw: object, *, refs: Collection[str]) -> Draft | None:
    """抢救一份没通过校对的稿件：删掉不存在的编号，丢掉没有依据的句子。

    剩下的只要还有标题、导语和至少一栏正文就能用；否则返回 None，由调用方降级为模板撰写。
    """
    if not isinstance(raw, Mapping):
        return None
    data = cast(Mapping[str, Any], raw)

    def grounded(value: object) -> str | None:
        if not isinstance(value, str):
            return None
        cleaned = normalize_citations(value)
        for ref in citations(cleaned):
            if ref not in refs:
                cleaned = cleaned.replace(f"[{ref}]", "")
        cleaned = cleaned.strip()
        return cleaned if citations(cleaned) and strip_citations(cleaned) else None

    def grounded_list(value: object, limit: int) -> tuple[str, ...]:
        if not isinstance(value, Sequence) or isinstance(value, str):
            return ()
        kept = (grounded(item) for item in cast(Sequence[object], value))
        return tuple(text for text in kept if text is not None)[:limit]

    headline = data.get("headline")
    lead = grounded(data.get("lead"))
    if not isinstance(headline, str) or not strip_citations(headline) or lead is None:
        return None

    sections: list[Section] = []
    raw_sections = data.get("sections")
    if isinstance(raw_sections, Sequence) and not isinstance(raw_sections, str):
        for entry in cast(Sequence[object], raw_sections):
            if not isinstance(entry, Mapping):
                continue
            fields = cast(Mapping[str, Any], entry)
            title, kicker = fields.get("title"), fields.get("kicker")
            paragraphs = grounded_list(fields.get("paragraphs"), 4)
            if isinstance(title, str) and title.strip() and paragraphs:
                sections.append(
                    Section(
                        title=strip_citations(title),
                        kicker=strip_citations(kicker) if isinstance(kicker, str) else "",
                        paragraphs=paragraphs,
                    )
                )
    if not sections:
        return None
    return Draft(
        headline=strip_citations(headline),
        lead=lead,
        highlights=grounded_list(data.get("highlights"), 6),
        sections=tuple(sections[:6]),
        watch=grounded_list(data.get("watch"), 4),
    )


# ---------------------------------------------------------------- 模型输出的解析


def extract_json(text: str) -> object | None:
    """从模型的完整输出里取出 JSON 对象。

    有的模型会在前后加说明文字，或者用 ``` 包起来：取第一个 { 到最后一个 } 之间的部分。
    解析不了时返回 None。
    """
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(text[start : end + 1])
    except ValueError:
        return None


def parse_partial(text: str) -> object | None:
    """解析还没写完的 JSON：补上缺的引号和括号。用于在生成过程中显示「写到一半的文章」。

    解析不了时从末尾一个字一个字地退，直到退到一个能补齐的位置（至多退 48 个字）。
    """
    start = text.find("{")
    if start < 0:
        return None
    fragment = text[start:]
    for _ in range(48):
        closed = _close(fragment)
        if closed is not None:
            try:
                return _scrub(json.loads(closed))
            except ValueError:
                pass
        fragment = fragment[:-1]
        if not fragment:
            break
    return None


_LONE_SURROGATE = re.compile("[\ud800-\udfff]")


def _scrub(value: object) -> object:
    """去掉孤立的代理项。

    模型把表情写成 \\uD83D\\uDE00 这样一对转义时，半截文字可能正好截在两者之间；
    解析出来的那半个字不是原文的一部分，也存不进数据库的 JSON 列。
    """
    if isinstance(value, str):
        return _LONE_SURROGATE.sub("", value)
    if isinstance(value, list):
        return [_scrub(item) for item in cast(list[object], value)]
    if isinstance(value, dict):
        return {key: _scrub(item) for key, item in cast(dict[str, object], value).items()}
    return value


def _close(fragment: str) -> str | None:
    """给半截 JSON 补上结尾。括号对不上（多出了右括号）时返回 None。"""
    stack: list[str] = []
    in_string = escaped = False
    for char in fragment:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char in "{[":
            stack.append(char)
        elif char in "}]":
            if not stack:
                return None
            stack.pop()

    tail = fragment
    if in_string:
        if escaped:
            tail = tail[:-1]  # 末尾是半个转义符
        tail += '"'
    else:
        tail = tail.rstrip()
        if tail.endswith(","):
            tail = tail[:-1]
        elif tail.endswith(":"):
            tail += "null"
    return tail + "".join("}" if opener == "{" else "]" for opener in reversed(stack))


def preview(text: str) -> dict[str, Any] | None:
    """把模型已经输出的半截文字整理成「写到一半的稿件」，只取认得的字段，不做校对。"""
    parsed = parse_partial(text)
    if not isinstance(parsed, Mapping):
        return None
    data = cast(Mapping[str, Any], parsed)

    def line(value: object) -> str:
        return trim_dangling(normalize_citations(value)) if isinstance(value, str) else ""

    def lines(value: object) -> list[str]:
        if not isinstance(value, Sequence) or isinstance(value, str):
            return []
        return [text for text in (line(item) for item in cast(Sequence[object], value)) if text]

    sections: list[dict[str, Any]] = []
    raw_sections = data.get("sections")
    if isinstance(raw_sections, Sequence) and not isinstance(raw_sections, str):
        for entry in cast(Sequence[object], raw_sections):
            if isinstance(entry, Mapping):
                fields = cast(Mapping[str, Any], entry)
                sections.append(
                    {
                        "title": line(fields.get("title")),
                        "kicker": line(fields.get("kicker")),
                        "paragraphs": lines(fields.get("paragraphs")),
                    }
                )
    return {
        "headline": line(data.get("headline")),
        "lead": line(data.get("lead")),
        "highlights": lines(data.get("highlights")),
        "sections": sections,
        "watch": lines(data.get("watch")),
    }
