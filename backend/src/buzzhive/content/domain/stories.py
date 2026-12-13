"""事件聚合与统一热度（纯逻辑）。见设计文档 6.3、6.4 节。

两件事：
  1. 判断两个条目是不是在讲同一件事，并据此把各榜单上的条目归成「事件」；
  2. 用倒数排名融合（Reciprocal Rank Fusion）给事件算一个跨平台的热度。

只用规则，不用任何模型。这里的函数都没有副作用，结果只取决于输入。
"""

import hashlib
import math
import unicodedata
from collections import defaultdict
from collections.abc import Hashable, Iterable, Sequence
from dataclasses import dataclass
from typing import Self

# ---------------------------------------------------------------- 比对规则的参数
#
# 2026-12-12 11:15 的 16 个榜单、316 个条目上实测（设计文档 6.3 节）：
#   SimHash 距离 ≤ 3 找到 15 对，全部正确，但都是规范化之后一字不差的标题；
#   「1.5亿养老金账户」与「1.5亿个养老金账户」这种只差一个字的，距离就有 8。
#   包含度规则补上了这类情况：0.8 以上的 4 对全部正确；
#   0.5 到 0.7 之间开始出现英文标题之间的误配，所以门槛取 0.8，并要求至少 6 个共同的二元组。

SIMHASH_DISTANCE = 3  # 汉明距离不超过它算近重复（设计文档 6.2 节的起始值）
SIMHASH_MIN_LENGTH = 5  # 规范化之后至少 5 个字（3 个三元组），SimHash 才有意义
CONTAINMENT = 0.8  # 较短标题的二元组至少有这么大比例出现在较长的标题里
MIN_SHARED = 6  # 并且共同的二元组至少这么多

# ---------------------------------------------------------------- 热度的参数（设计文档 6.4 节）

K = 10  # 倒数排名融合的平滑常数：第 n 名得 w / (K + n)
STREAM_RANK = 15  # 快讯没有位次，按第 15 名算
IMPORTANT_RANK = 3  # 平台标了「重要」的快讯按第 3 名算
# 快讯站之间互相转载很常见：快讯来源的分打六折，免得几家快讯站同时转发一条就排到最前
STREAM_WEIGHT = 0.6
REFERENCE = 3 / (K + 1)  # 三个平台同时第一，记为热度 100


# ---------------------------------------------------------------- 标题指纹


def match_key(title: str) -> str:
    """比较用的标题：全角转半角、统一大小写，只留文字与数字。

    标点、空白、表情都去掉，所以「官方通报“旅客衣服被高铁车门夹住”」
    与「官方通报旅客衣服被高铁车门夹住」得到同一个结果。
    """
    folded = unicodedata.normalize("NFKC", title).casefold()
    return "".join(ch for ch in folded if ch.isalnum())


def ngrams(text: str, n: int) -> list[str]:
    """连续的 n 个字。不足 n 个字时为空。"""
    return [text[i : i + n] for i in range(len(text) - n + 1)]


def simhash(text: str) -> int:
    """64 位 SimHash，特征取字符三元组。措辞几乎相同的两段文字，结果只差几位。"""
    weights = [0] * 64
    for gram in ngrams(text, 3):
        digest = int.from_bytes(hashlib.blake2b(gram.encode(), digest_size=8).digest())
        for bit in range(64):
            weights[bit] += 1 if digest >> bit & 1 else -1
    return sum(1 << bit for bit, weight in enumerate(weights) if weight > 0)


@dataclass(frozen=True, slots=True)
class Fingerprint:
    """一个条目用来比对的特征。"""

    source: str  # 数据源
    url: str  # 规范化 URL
    simhash: int | None  # 标题太短时为 None，不参与 SimHash 比对
    grams: frozenset[str]  # 标题的字符二元组

    @classmethod
    def of(cls, *, source: str, title: str, canonical_url: str) -> Self:
        key = match_key(title)
        return cls(
            source=source,
            url=canonical_url,
            simhash=simhash(key) if len(key) >= SIMHASH_MIN_LENGTH else None,
            grams=frozenset(ngrams(key, 2)),
        )


def same_story(a: Fingerprint, b: Fingerprint) -> bool:
    """两个条目是不是在讲同一件事。满足任一条即可：

      1. 规范化 URL 相同，例如 Hacker News 的帖子指向某个 GitHub 仓库；
      2. 标题 SimHash 的汉明距离不超过 3，即措辞几乎一样；
      3. 较短标题的二元组至少八成出现在较长的标题里，且至少 6 个，
         即一个平台用短语、另一个平台用完整的句子说同一件事。

    只比较不同数据源的条目。有的快讯站给所有条目同一个链接，
    同一数据源内部按链接比对会把它们并成一件事。
    宁可漏并，不可错并：漏并只是多出一行，错并会把两件事说成一件。
    """
    if a.source == b.source:
        return False
    if a.url == b.url:
        return True
    if (
        a.simhash is not None
        and b.simhash is not None
        and (a.simhash ^ b.simhash).bit_count() <= SIMHASH_DISTANCE
    ):
        return True
    small, large = (a.grams, b.grams) if len(a.grams) <= len(b.grams) else (b.grams, a.grams)
    shared = len(small & large)
    return shared >= MIN_SHARED and shared >= CONTAINMENT * len(small)


# ---------------------------------------------------------------- 聚类


def cluster(items: Sequence[tuple[Hashable, Fingerprint]]) -> list[list[int]]:
    """把条目归成事件：单遍聚类（设计文档 6.3 节）。

    items 是（条目的键，指纹），按给定的顺序逐条处理：
      - 键相同的是同一个条目（例如同时在 GitHub 日榜和周榜上的仓库），直接并入它已在的事件；
      - 否则与已有事件的成员逐一比对，并入最早建立的那个匹配的事件；
      - 都不匹配就新建一个事件。
    调用方按得分从高到低排好顺序，事件就由它得分最高的条目建立。

    一个条目只并入一个事件：即使它同时像两个已有的事件，也不会把这两个事件连成一个。

    返回各事件的成员下标，事件按建立的先后排列。每个下标恰好出现一次。
    """
    groups: list[list[int]] = []
    group_of: list[int] = []  # 条目下标 → 事件序号
    by_key: dict[Hashable, int] = {}
    by_url: defaultdict[str, list[int]] = defaultdict(list)
    by_gram: defaultdict[str, list[int]] = defaultdict(list)

    for index, (key, fingerprint) in enumerate(items):
        found = by_key.get(key)
        if found is None:
            # 候选只看链接相同、或至少共享一个二元组的条目：标题相近的两条必然共享二元组
            candidates = set(by_url.get(fingerprint.url, ()))
            for gram in fingerprint.grams:
                candidates.update(by_gram.get(gram, ()))
            matched = [group_of[i] for i in candidates if same_story(fingerprint, items[i][1])]
            found = min(matched, default=None)
        if found is None:
            found = len(groups)
            groups.append([])
        groups[found].append(index)
        group_of.append(found)
        by_key.setdefault(key, found)
        by_url[fingerprint.url].append(index)
        for gram in fingerprint.grams:
            by_gram[gram].append(index)
    return groups


# ---------------------------------------------------------------- 热度


def position_score(rank: int | None, *, important: bool = False, weight: float = 1.0) -> float:
    """一个条目的位次分：w / (K + 位次)。没有位次的快讯用伪位次。"""
    position = rank if rank is not None else IMPORTANT_RANK if important else STREAM_RANK
    return weight / (K + position)


def fused_score(scores: Iterable[tuple[str, float]]) -> float:
    """事件的位次信号 R：同一数据源的几个榜单只取最高分，再跨数据源相加。

    scores 是（数据源，位次分）。出现的平台越多分越高，而同一平台的几个榜单不会重复计分。
    """
    best: dict[str, float] = {}
    for source, score in scores:
        best[source] = max(score, best.get(source, 0.0))
    return sum(best.values())


def heat(score: float) -> int:
    """位次信号换算成 0 到 100 的热度。三个平台同时第一是 100，超过也记 100。"""
    return round(100 * min(1.0, score / REFERENCE))


# 在榜满多少小时，时长的加成封顶（得分翻倍）
FULL_BONUS_HOURS = 24.0


def window_score(score: float, hours: float) -> float:
    """一段时间窗口里的得分：位次信号乘以在榜时长的加成（设计文档 6.5 节）。

    W = R · (1 + min(1, ln(1 + 在榜小时数) / ln(1 + 24)))

    加成在 1 到 2 倍之间，按对数增长，在榜满一天封顶：在榜两小时是 1.34 倍，六小时 1.6 倍。
    时长只是修正，不能盖过位次与平台数：榜单更替慢的平台上，条目动辄在榜一整天，
    加成不封顶的话，它们会排到同时上了好几个平台的大新闻前面。
    """
    bonus = min(1.0, math.log1p(max(hours, 0.0)) / math.log1p(FULL_BONUS_HOURS))
    return score * (1.0 + bonus)
