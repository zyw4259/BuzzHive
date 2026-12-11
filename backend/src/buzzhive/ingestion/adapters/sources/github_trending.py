"""GitHub Trending。

GitHub 没有 Trending 的官方 API，只能解析 github.com/trending 页面（接入层级 T4）。
配置：since = daily | weekly | monthly；language 可选。
"""

from collections.abc import Mapping, Sequence
from typing import Any

from selectolax.lexbor import LexborHTMLParser, LexborNode

from buzzhive.ingestion.adapters.sources._parsing import (
    clean,
    compact,
    opt_text,
    parse_records,
    to_int,
)
from buzzhive.ingestion.adapters.sources.registry import register
from buzzhive.ingestion.application.ports import HttpClient
from buzzhive.ingestion.domain.entry import RawEntry

_BASE = "https://github.com"


@register("github_trending")
class GitHubTrendingAdapter:
    async def fetch(self, config: Mapping[str, Any], http: HttpClient) -> Sequence[RawEntry]:
        since = str(config.get("since", "daily"))
        language = config.get("language")
        url = f"{_BASE}/trending/{language}" if language else f"{_BASE}/trending"
        response = await http.get(url, params={"since": since})
        articles = LexborHTMLParser(response.text).css("article.Box-row")
        return parse_records(articles, lambda article: _build(article, since))


def _build(article: LexborNode, since: str) -> RawEntry:
    link = article.css_first("h2 a")
    if link is None:
        raise ValueError("找不到仓库链接")
    full_name = (link.attributes.get("href") or "").strip("/")
    if full_name.count("/") != 1:
        raise ValueError(f"仓库路径不符合 owner/repo：{full_name!r}")

    description = article.css_first("p")
    language = article.css_first('span[itemprop="programmingLanguage"]')
    period_stars = next(
        (
            to_int(span.text())
            for span in article.css("span.d-inline-block.float-sm-right")
            if "star" in span.text()
        ),
        None,
    )
    return RawEntry(
        external_id=full_name,
        title=full_name,
        url=f"{_BASE}/{full_name}",
        heat=float(period_stars) if period_stars is not None else None,
        excerpt=opt_text(description.text()) if description is not None else None,
        author=full_name.split("/")[0],
        extra=compact(
            {
                "language": clean(language.text()) if language is not None else None,
                "stars": _count(article, f"/{full_name}/stargazers"),
                "forks": _count(article, f"/{full_name}/forks"),
                "stars_in_period": period_stars,
                "period": since,
            }
        ),
    )


def _count(article: LexborNode, href: str) -> int | None:
    node = article.css_first(f'a[href="{href}"]')
    return to_int(node.text()) if node is not None else None
