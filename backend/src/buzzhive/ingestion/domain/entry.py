"""原始条目：所有数据源适配器的统一输出。"""

import hashlib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any

from buzzhive.shared.types import FeedKind


@dataclass(frozen=True, slots=True)
class RawEntry:
    """适配器从数据源解析出的一条内容。"""

    external_id: str  # 平台内唯一标识
    title: str
    url: str
    rank: int | None = None  # 榜单位次，从 1 开始；流型 Feed 为 None
    heat: float | None = None  # 平台原始热度，只在同一平台内可比
    excerpt: str | None = None  # 平台自带的说明或摘要
    author: str | None = None
    published_at: datetime | None = None
    extra: Mapping[str, Any] = field(default_factory=dict[str, Any])  # star、评论数等

    def __post_init__(self) -> None:
        if not self.external_id.strip():
            raise ValueError("external_id 不能为空")
        if not self.title.strip():
            raise ValueError("title 不能为空")
        if not self.url.startswith(("http://", "https://")):
            raise ValueError(f"url 必须是 http(s) 地址：{self.url!r}")
        if self.rank is not None and self.rank < 1:
            raise ValueError("rank 从 1 开始")
        if self.published_at is not None and self.published_at.tzinfo is None:
            raise ValueError("published_at 必须带时区")


def prepare_entries(entries: Iterable[RawEntry], kind: FeedKind) -> list[RawEntry]:
    """整理适配器的输出：按 external_id 去重，并统一位次。

    榜单型：若适配器给了位次就按位次排序，然后一律重新编号为 1..n，保证位次连续。
    流型：清空位次。
    """
    seen: set[str] = set()
    unique: list[RawEntry] = []
    for entry in entries:
        if entry.external_id in seen:
            continue
        seen.add(entry.external_id)
        unique.append(entry)

    if kind is FeedKind.STREAM:
        return [replace(e, rank=None) for e in unique]

    if all(e.rank is not None for e in unique):
        unique.sort(key=lambda e: e.rank or 0)  # sort 是稳定排序
    return [replace(e, rank=position) for position, e in enumerate(unique, start=1)]


def content_hash(entries: Sequence[RawEntry], kind: FeedKind) -> str:
    """榜单内容指纹，用于判断「和上次相比有没有变」。

    只看有哪些条目、顺序如何，不看热度值：热度每分钟都在变，
    但只有成员或位次变了才值得写一份新快照。流型 Feed 不关心顺序。
    """
    ids = [e.external_id for e in entries]
    if kind is FeedKind.STREAM:
        ids.sort()
    digest = hashlib.sha256("\x1f".join(ids).encode("utf-8"))
    return digest.hexdigest()[:32]
