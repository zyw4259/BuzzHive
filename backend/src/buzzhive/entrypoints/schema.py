"""汇总全部表定义，供数据库迁移使用。

各上下文的表登记在同一个 MetaData 上；导入它们的模块才会完成登记，
所以这里把所有 tables 模块都导入一遍。
"""

from buzzhive.content.adapters.persistence import tables as content_tables
from buzzhive.editorial.adapters.persistence import tables as editorial_tables
from buzzhive.ingestion.adapters.persistence import tables as ingestion_tables
from buzzhive.platform import outbox
from buzzhive.platform.db import metadata

__all__ = ["content_tables", "editorial_tables", "ingestion_tables", "metadata", "outbox"]
