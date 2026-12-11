"""条目标准化（纯逻辑）：不同数据源的原始条目在这里变成统一、干净的形态。"""

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

TITLE_LIMIT = 300
EXCERPT_LIMIT = 500

# 只去掉公认的跟踪参数。像 from、ref 这类名字在不少网站里有实际含义，不动它们。
_TRACKING_PREFIXES = ("utm_",)
_TRACKING_PARAMS = frozenset(
    {"spm", "gclid", "fbclid", "share_source", "share_medium", "vd_source", "share_token"}
)
_WHITESPACE = re.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class ItemDraft:
    """标准化之后、等待入库的条目。"""

    external_id: str
    title: str
    url: str
    canonical_url: str
    rank: int | None
    heat: float | None
    excerpt: str | None
    author: str | None
    published_at: datetime | None
    extra: Mapping[str, Any]


def canonicalize_url(url: str) -> str:
    """把 URL 规范成稳定形式，使同一个页面的不同写法得到相同的结果。

    做四件事：协议与主机名小写；去掉默认端口；去掉片段；去掉跟踪参数。
    保留其余查询参数及其顺序，因为有些网站的参数顺序是有意义的。
    """
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    port = parts.port
    if port is not None and (scheme, port) not in {("http", 80), ("https", 443)}:
        host = f"{host}:{port}"
    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key not in _TRACKING_PARAMS and not key.startswith(_TRACKING_PREFIXES)
    ]
    path = parts.path or "/"
    return urlunsplit((scheme, host, path, urlencode(query), ""))


def clean_text(text: str, limit: int) -> str:
    """统一 Unicode 组合形式、压缩空白、去除不可见字符，并限制长度。

    用 NFC 而不是 NFKC：NFKC 会把中文的全角标点（，：？）改成半角，
    那适合做相似度比较，不适合用在要展示给人看的标题上。
    """
    normalized = unicodedata.normalize("NFC", text)
    visible = "".join(ch for ch in normalized if ch.isprintable() or ch.isspace())
    collapsed = _WHITESPACE.sub(" ", visible).strip()
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[: limit - 1].rstrip() + "…"


def normalize_entry(
    *,
    external_id: str,
    title: str,
    url: str,
    rank: int | None,
    heat: float | None,
    excerpt: str | None,
    author: str | None,
    published_at: datetime | None,
    extra: Mapping[str, Any],
) -> ItemDraft:
    cleaned_title = clean_text(title, TITLE_LIMIT)
    cleaned_excerpt = clean_text(excerpt, EXCERPT_LIMIT) if excerpt else None
    if cleaned_excerpt == cleaned_title:
        cleaned_excerpt = None  # 摘要与标题相同等于没有摘要
    return ItemDraft(
        external_id=external_id.strip(),
        title=cleaned_title,
        url=url.strip(),
        canonical_url=canonicalize_url(url),
        rank=rank,
        heat=heat,
        excerpt=cleaned_excerpt or None,
        author=clean_text(author, 100) or None if author else None,
        published_at=published_at,
        extra=extra,
    )
