"""每条路由只注入本模块的服务。容器和资源的生命周期由应用管理。"""

from typing import Annotated

from fastapi import Depends, Request

from buzzhive.content.module import Content
from buzzhive.editorial.module import Editorial
from buzzhive.entrypoints.bootstrap import Container
from buzzhive.ingestion.module import Feeds
from buzzhive.platform.outbox import OutboxRelay


def _container(request: Request) -> Container:
    return request.app.state.container


async def _content(request: Request) -> Content:
    return _container(request).content


async def _editorial(request: Request) -> Editorial:
    return _container(request).editorial


async def _feeds(request: Request) -> Feeds:
    return _container(request).feeds


async def _relay(request: Request) -> OutboxRelay:
    return _container(request).relay


ContentDep = Annotated[Content, Depends(_content)]
EditorialDep = Annotated[Editorial, Depends(_editorial)]
FeedsDep = Annotated[Feeds, Depends(_feeds)]
RelayDep = Annotated[OutboxRelay, Depends(_relay)]
