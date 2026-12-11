"""测试公共夹具。

集成测试需要一个真实的 PostgreSQL：
- 默认用 Testcontainers 临时启动一个容器（需要 Docker 在运行），测试结束即销毁；
- 设置环境变量 BUZZHIVE_TEST_DATABASE_URL 可以改用现成的数据库（例如 CI 的服务容器）。
没有 Docker 时集成测试自动跳过，单元测试与契约测试不受影响。
"""

import json
import os
import zlib
from collections.abc import AsyncGenerator, Generator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from buzzhive.entrypoints.bootstrap import Container, build_container
from buzzhive.entrypoints.schema import metadata
from buzzhive.ingestion.adapters.http.cassette import CassetteStore, ReplayHttpGateway
from buzzhive.ingestion.application.fetch_feed import FetchReport
from buzzhive.ingestion.application.ports import HttpClient, HttpResponse
from buzzhive.ingestion.domain.errors import SourceError
from buzzhive.platform.db import create_engine
from buzzhive.platform.settings import Settings
from buzzhive.shared.clock import FixedClock

# 资源回收容器（ryuk）需要额外拉取镜像；夹具自己负责停止数据库容器，不依赖它。
os.environ.setdefault("TESTCONTAINERS_RYUK_DISABLED", "true")

BACKEND = Path(__file__).parent.parent
CASSETTES = BACKEND / "tests" / "fixtures" / "cassettes"
T0 = datetime(2026, 12, 11, 8, 0, tzinfo=UTC)
POSTGRES_IMAGE = "postgres:16-alpine"


# ---------------------------------------------------------------- 数据库


@pytest.fixture(scope="session")
def database_url() -> Generator[str]:
    configured = os.environ.get("BUZZHIVE_TEST_DATABASE_URL")
    if configured:
        yield configured
        return

    try:
        from testcontainers.community.postgres import PostgresContainer

        container = PostgresContainer(POSTGRES_IMAGE, driver="psycopg")
        container.start()
    except Exception as exc:
        pytest.skip(f"无法启动 PostgreSQL 容器（需要 Docker 在运行）：{exc}")
    try:
        yield container.get_connection_url()
    finally:
        container.stop()


@pytest.fixture(scope="session")
def migrated_database_url(database_url: str) -> str:
    """用迁移脚本建表：集成测试因此同时验证了迁移脚本本身。"""
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    config.attributes["configure_logging"] = False
    command.upgrade(config, "head")
    return database_url


@pytest_asyncio.fixture(scope="session")
async def engine(migrated_database_url: str) -> AsyncGenerator[AsyncEngine]:
    engine = create_engine(migrated_database_url)
    yield engine
    await engine.dispose()


# ---------------------------------------------------------------- 可编程的 HTTP 网关


class _CannedHttp:
    def __init__(self, body: str) -> None:
        self._body = body

    async def get(
        self,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> HttpResponse:
        return HttpResponse(url=url, status=200, content_type="application/json", text=self._body)


class _FailingHttp:
    def __init__(self, error: SourceError) -> None:
        self._error = error

    async def get(
        self,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> HttpResponse:
        raise self._error


@dataclass
class ScriptedGateway:
    """测试用网关：可以给某个 Feed 指定响应内容或故障，其余 Feed 回放录像。"""

    bodies: dict[str, str] = field(default_factory=dict[str, str])
    failures: dict[str, SourceError] = field(default_factory=dict[str, SourceError])
    _replay: ReplayHttpGateway = field(
        default_factory=lambda: ReplayHttpGateway(CassetteStore(CASSETTES))
    )

    @asynccontextmanager
    async def session(self, feed_slug: str) -> AsyncGenerator[HttpClient]:
        if feed_slug in self.failures:
            yield _FailingHttp(self.failures[feed_slug])
        elif feed_slug in self.bodies:
            yield _CannedHttp(self.bodies[feed_slug])
        else:
            async with self._replay.session(feed_slug) as http:
                yield http

    def set_v2ex_board(self, *titles: str) -> None:
        """让 v2ex-hot 返回指定标题组成的榜单（它用声明式 JSON 适配器，响应很好伪造）。"""
        self.bodies["v2ex-hot"] = json.dumps(
            [
                {
                    "id": zlib.crc32(title.encode()),
                    "title": title,
                    "url": f"https://www.v2ex.com/t/{zlib.crc32(title.encode())}",
                    "content": f"{title} 的正文",
                    "member": {"username": "tester"},
                    "created": 1796973216,
                    "replies": 3,
                    "node": {"title": "测试"},
                }
                for title in titles
            ],
            ensure_ascii=False,
        )


# ---------------------------------------------------------------- 组装好的应用


@dataclass
class TestApp:
    __test__ = False  # 不是测试类，别让 pytest 收集

    container: Container
    clock: FixedClock
    gateway: ScriptedGateway
    engine: AsyncEngine

    async def fetch(self, slug: str, *, deliver: bool = True) -> FetchReport:
        """抓取一个 Feed；deliver=True 时顺带把事件投递完（即完成入库）。"""
        async with self.container.ingestion_uow() as uow:
            feed = await uow.feeds.get_by_slug(slug)
        assert feed is not None, f"没有这个 Feed：{slug}"
        report = await self.container.fetch_feed.execute(feed.id)
        if deliver:
            await self.container.relay.drain()
        return report

    async def scalar(self, sql: str, **params: object) -> object:
        async with self.engine.connect() as conn:
            return (await conn.execute(text(sql), params)).scalar_one()

    async def execute(self, sql: str, **params: object) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(text(sql), params)


@pytest_asyncio.fixture
async def app(engine: AsyncEngine) -> AsyncGenerator[TestApp]:
    async with engine.begin() as conn:
        tables = ", ".join(table.name for table in metadata.sorted_tables)
        await conn.execute(text(f"TRUNCATE {tables} CASCADE"))

    clock = FixedClock(T0)
    gateway = ScriptedGateway()
    container = build_container(
        Settings(http_mode="replay", cassette_dir=CASSETTES),
        engine=engine,
        clock=clock,
        gateway=gateway,
    )
    await container.sync_catalog.execute()
    try:
        yield TestApp(container=container, clock=clock, gateway=gateway, engine=engine)
    finally:
        await container.http.aclose()  # 引擎是会话级共享的，这里不关闭
