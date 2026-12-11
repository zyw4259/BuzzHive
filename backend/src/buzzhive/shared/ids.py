"""主键生成。

统一使用 UUIDv7：高位是毫秒时间戳，因此按生成时间有序，对 B 树索引友好，
同时不像自增整数那样对外暴露数量。
"""

from uuid import UUID, uuid7


def new_id() -> UUID:
    return uuid7()
