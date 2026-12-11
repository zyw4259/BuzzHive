"""采集域的错误分类。

分类决定后续处理方式：瞬时故障已在 HTTP 层重试过；被拒绝与解析漂移重试没有意义。
三者都计入熔断器的失败次数。
"""


class SourceError(Exception):
    """数据源抓取失败的基类。"""


class SourceUnavailable(SourceError):
    """瞬时故障：网络错误、超时、5xx、429，且 HTTP 层的重试已耗尽。"""


class SourceRejected(SourceError):
    """对方明确拒绝：401、403、404 等 4xx。"""


class ParseDrift(SourceError):
    """响应的结构与预期不符，通常意味着对方改版了。"""
