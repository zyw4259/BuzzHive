"""按需取公开 README 中的说明文字。文档取不到时保留榜单简介。"""

import asyncio
import re
from collections.abc import Sequence

import httpx
from selectolax.lexbor import LexborHTMLParser

from buzzhive.editorial.domain.material import PROJECT_LIMIT

_NAME = re.compile(r"[A-Za-z0-9-]{1,39}/(?!\.{1,2}$)[A-Za-z0-9_.-]{1,100}")
_MAX_BYTES = 256 * 1024
_MAX_CHARS = 1600


def _extract(html: bytes) -> str:
    tree = LexborHTMLParser(html)
    tree.strip_tags(["pre", "script", "style", "svg", "img", "nav", "video", "iframe"])
    pieces: list[str] = []
    length = 0
    # 先取说明文字，避免安装/兼容性表格用完篇幅。
    for node in [*tree.css("p, li"), *tree.css("tr")]:
        if node.tag != "p" and node.css_first("p") is not None:
            continue
        text = " ".join(node.text(separator=" ").split())
        if len(text) < 12 or text in pieces or text.startswith(("http://", "https://")):
            continue
        pieces.append(text[:450])
        length += len(pieces[-1])
        if length >= _MAX_CHARS:
            break
    return "\n".join(pieces)[:_MAX_CHARS]


class GitHubReadmes:
    def __init__(
        self, user_agent: str, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._user_agent = user_agent
        self._transport = transport

    async def excerpts(self, names: Sequence[str]) -> dict[str, str]:
        result: dict[str, str] = {}
        slots = asyncio.Semaphore(3)

        async def fetch(name: str) -> None:
            if not _NAME.fullmatch(name):
                return
            try:
                async with slots, client.stream("GET", f"/repos/{name}/readme") as response:
                    if response.status_code != 200:
                        return
                    buf = bytearray()
                    async for chunk in response.aiter_bytes(16_384):
                        buf.extend(chunk)
                        if len(buf) >= _MAX_BYTES:
                            break
                    if buf and (excerpt := _extract(bytes(buf))):
                        result[name] = excerpt
            except httpx.HTTPError, ValueError:
                return

        # 固定主机，不跟随重定向，不使用模型凭据；总超时保留已完成的结果。
        async with httpx.AsyncClient(
            base_url="https://api.github.com",
            headers={"Accept": "application/vnd.github.html+json", "User-Agent": self._user_agent},
            timeout=6,
            transport=self._transport,
        ) as client:
            try:
                async with asyncio.timeout(15):
                    await asyncio.gather(
                        *(fetch(name) for name in dict.fromkeys(names[:PROJECT_LIMIT]))
                    )
            except TimeoutError:
                pass
        return result
