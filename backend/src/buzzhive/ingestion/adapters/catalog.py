"""从 YAML 文件加载数据源目录。"""

import re
from collections.abc import Sequence
from datetime import timedelta
from importlib import resources
from pathlib import Path
from typing import Any

import yaml

from buzzhive.ingestion.domain.feed import FeedDef, SourceDef
from buzzhive.shared.types import FeedKind, ItemType

_INTERVAL = re.compile(r"^(\d+)\s*([smh])$")
_SECONDS = {"s": 1, "m": 60, "h": 3600}
_SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


class CatalogError(ValueError):
    """目录文件有误。属于配置错误，启动时立即失败。"""


def parse_interval(text: str) -> timedelta:
    match = _INTERVAL.match(str(text).strip())
    if match is None:
        raise CatalogError(f"无法识别的周期 {text!r}，应形如 30s、10m、6h")
    return timedelta(seconds=int(match.group(1)) * _SECONDS[match.group(2)])


class YamlCatalog:
    def __init__(self, sources: Sequence[SourceDef]) -> None:
        self._sources = tuple(sources)

    def sources(self) -> Sequence[SourceDef]:
        return self._sources

    def adapter_names(self) -> set[str]:
        return {feed.adapter for source in self._sources for feed in source.feeds}

    @classmethod
    def builtin(cls) -> YamlCatalog:
        text = (
            resources.files("buzzhive.ingestion.adapters.sources")
            .joinpath("catalog.yaml")
            .read_text(encoding="utf-8")
        )
        return cls.from_text(text)

    @classmethod
    def from_path(cls, path: Path) -> YamlCatalog:
        return cls.from_text(path.read_text(encoding="utf-8"))

    @classmethod
    def from_text(cls, text: str) -> YamlCatalog:
        document: Any = yaml.safe_load(text)
        if not isinstance(document, dict) or not isinstance(document.get("sources"), list):
            raise CatalogError("目录文件的顶层应为 sources 列表")

        sources: list[SourceDef] = []
        seen: set[str] = set()
        for raw_source in document["sources"]:
            source = _parse_source(raw_source)
            for slug in (source.slug, *(feed.slug for feed in source.feeds)):
                if slug in seen:
                    raise CatalogError(f"slug 重复：{slug}")
                seen.add(slug)
            sources.append(source)
        return cls(sources)


def _parse_source(raw: Any) -> SourceDef:
    try:
        return SourceDef(
            slug=_slug(raw["slug"]),
            name=str(raw["name"]),
            category=str(raw["category"]),
            homepage=str(raw["homepage"]),
            feeds=tuple(_parse_feed(feed) for feed in raw["feeds"]),
        )
    except (KeyError, TypeError) as exc:
        raise CatalogError(f"数据源定义不完整：{raw!r}（{exc!r}）") from exc


def _parse_feed(raw: Any) -> FeedDef:
    try:
        return FeedDef(
            slug=_slug(raw["slug"]),
            name=str(raw["name"]),
            kind=FeedKind(raw["kind"]),
            item_type=ItemType(raw["item_type"]),
            adapter=str(raw["adapter"]),
            interval=parse_interval(raw["interval"]),
            min_entries=int(raw.get("min_entries", 1)),
            config=dict(raw.get("config") or {}),
            heat_label=str(raw["heat_label"]) if raw.get("heat_label") else None,
        )
    except (KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, CatalogError):
            raise
        raise CatalogError(f"Feed 定义有误：{raw!r}（{exc!r}）") from exc


def _slug(value: Any) -> str:
    text = str(value)
    if _SLUG.match(text) is None:
        raise CatalogError(f"slug 只能由小写字母、数字和连字符组成：{text!r}")
    return text
