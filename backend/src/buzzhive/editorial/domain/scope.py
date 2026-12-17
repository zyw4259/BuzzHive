"""范围：一篇解读看的是哪些平台（设计文档 6.5 节）。

范围是内置的主题：全网、每个领域、每个平台各一个，由数据源目录直接得出。
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Self


class ScopeKind(StrEnum):
    ALL = "all"  # 全网
    CATEGORY = "category"  # 一个领域：综合、技术、金融
    SOURCE = "source"  # 一个平台


@dataclass(frozen=True, slots=True)
class Scope:
    kind: ScopeKind
    value: str | None = None  # 领域或数据源的 slug；全网时为 None

    def __post_init__(self) -> None:
        if (self.kind is ScopeKind.ALL) != (self.value is None):
            raise ValueError("全网不带取值，领域与平台必须带取值")

    @property
    def key(self) -> str:
        """写进数据库和网址的键：all、category:tech、source:weibo。"""
        return self.kind.value if self.value is None else f"{self.kind.value}:{self.value}"

    @property
    def category(self) -> str | None:
        return self.value if self.kind is ScopeKind.CATEGORY else None

    @property
    def source(self) -> str | None:
        return self.value if self.kind is ScopeKind.SOURCE else None

    @property
    def is_project_guide(self) -> bool:
        """只有 GitHub 单平台刊期按仓库出刊，技术领域和全网仍按话题写。"""
        return self.source == "github"

    @classmethod
    def all(cls) -> Self:
        return cls(ScopeKind.ALL)

    @classmethod
    def parse(cls, key: str) -> Self:
        """从键还原。写法不对时抛 ValueError。"""
        kind, _, value = key.partition(":")
        if kind == ScopeKind.ALL and not value:
            return cls(ScopeKind.ALL)
        if kind in (ScopeKind.CATEGORY, ScopeKind.SOURCE) and value:
            return cls(ScopeKind(kind), value)
        raise ValueError(f"看不懂的范围：{key!r}")


@dataclass(frozen=True, slots=True)
class ScopeInfo:
    """一个可选的范围，连同给人看的名字。"""

    scope: Scope
    label: str  # 全网、技术、微博
    category: str | None  # 平台所属的领域；全网为 None
    sources: int  # 包含几个平台
