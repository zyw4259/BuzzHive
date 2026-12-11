"""适配器注册表。

新增数据源 = 在本包下新增一个模块并用 `@register("名字")` 装饰适配器类，
不需要修改任何已有文件（开闭原则）。
"""

import importlib
import pkgutil
from collections.abc import Callable

from buzzhive.ingestion.application.ports import SourceAdapter


class InMemoryAdapterRegistry:
    def __init__(self) -> None:
        self._adapters: dict[str, SourceAdapter] = {}

    def add(self, name: str, adapter: SourceAdapter) -> None:
        if name in self._adapters:
            raise ValueError(f"适配器名重复：{name}")
        self._adapters[name] = adapter

    def get(self, name: str) -> SourceAdapter:
        try:
            return self._adapters[name]
        except KeyError:
            raise LookupError(f"没有名为 {name!r} 的适配器，已注册：{self.names()}") from None

    def names(self) -> list[str]:
        return sorted(self._adapters)


_builtin = InMemoryAdapterRegistry()
_loaded = False


def register[T: SourceAdapter](name: str) -> Callable[[type[T]], type[T]]:
    """类装饰器：把适配器实例登记到内置注册表。适配器必须可以无参构造。"""

    def decorator(cls: type[T]) -> type[T]:
        _builtin.add(name, cls())
        return cls

    return decorator


def builtin_registry() -> InMemoryAdapterRegistry:
    """导入本包下的全部适配器模块（触发注册），返回内置注册表。"""
    global _loaded
    if not _loaded:
        package = importlib.import_module(__package__ or "")
        for module in pkgutil.iter_modules(package.__path__):
            if not module.name.startswith("_") and module.name != "registry":
                importlib.import_module(f"{package.__name__}.{module.name}")
        _loaded = True
    return _builtin
