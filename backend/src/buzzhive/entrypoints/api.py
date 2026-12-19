"""FastAPI 应用的生命周期和路由装配。"""

import asyncio
import contextlib
from collections.abc import AsyncGenerator
from contextlib import aclosing, asynccontextmanager
from pathlib import Path

from fastapi import FastAPI

from buzzhive.entrypoints.bootstrap import Container
from buzzhive.entrypoints.edition_loop import EditionLoop
from buzzhive.entrypoints.http.boards import router as boards_router
from buzzhive.entrypoints.http.editions import router as editions_router
from buzzhive.entrypoints.http.feeds import router as feeds_router
from buzzhive.entrypoints.http.web import serve_web
from buzzhive.platform.logging import configure_logging
from buzzhive.platform.settings import get_settings


def create_app(container: Container | None = None, *, web_dir: Path | None = None) -> FastAPI:
    """创建应用。

    测试时传入已组装好的容器；正常启动时按环境变量自行组装。
    web_dir 是前端构建产物的目录，里面有 index.html 时一并对外提供。
    """

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        if container is not None:
            yield  # 容器由调用方持有并负责关闭
            return
        settings = get_settings()
        configure_logging(settings.log_level)
        async with aclosing(Container(settings)) as owned:
            app.state.container = owned
            runner: asyncio.Task[None] | None = None
            if settings.edition_runner:
                app.state.edition_loop = EditionLoop(
                    owned.editorial, limit=settings.editorial_concurrency
                )
                runner = asyncio.create_task(app.state.edition_loop.run(), name="edition-loop")
            try:
                yield
            finally:
                if runner is not None:
                    app.state.edition_loop.stop()
                    with contextlib.suppress(asyncio.CancelledError):
                        await runner

    app = FastAPI(title="BuzzHive", version="0.3.0", lifespan=lifespan)
    app.state.edition_loop = None
    if container is not None:
        app.state.container = container
    app.include_router(editions_router)

    @app.get("/healthz", tags=["运维"])
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(boards_router)
    app.include_router(feeds_router)

    site = web_dir
    if site is None and container is None:
        site = get_settings().web_dir
    if site is not None and (site / "index.html").is_file():
        serve_web(app, site.resolve())
    return app
