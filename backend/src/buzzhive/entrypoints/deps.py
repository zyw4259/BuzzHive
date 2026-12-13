"""HTTP 接口各模块共用的依赖。"""

from typing import Annotated

from fastapi import Depends, Request

from buzzhive.entrypoints.bootstrap import Container


def get_container(request: Request) -> Container:
    return request.app.state.container


ContainerDep = Annotated[Container, Depends(get_container)]
