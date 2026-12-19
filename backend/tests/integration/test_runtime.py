"""进程资源、单连接投递和退出顺序。"""

import asyncio
from contextlib import aclosing
from datetime import timedelta
from uuid import UUID

import httpx
import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from buzzhive.entrypoints import api
from buzzhive.entrypoints.bootstrap import Container
from buzzhive.entrypoints.worker import Worker
from buzzhive.ingestion.application.fetch_feed import FetchReport
from tests.conftest import TestApp

pytestmark = pytest.mark.integration


async def test_relay_consumes_using_one_connection_and_preserves_borrowed_engine(
    app: TestApp,
) -> None:
    await app.fetch("weibo-hot", deliver=False)
    engine = create_async_engine(app.engine.url, pool_size=1, max_overflow=0, pool_timeout=0.5)
    pool = engine.pool
    try:
        async with aclosing(
            Container(app.container.settings, engine=engine, clock=app.clock)
        ) as runtime:
            assert await runtime.relay.drain() == 2
        assert engine.pool is pool
        assert await app.scalar("SELECT count(*) FROM items") == 50
    finally:
        await engine.dispose()


async def test_unknown_events_survive_a_rolling_upgrade(app: TestApp) -> None:
    await app.fetch("weibo-hot", deliver=False)
    await app.execute("UPDATE outbox_events SET event_type='new.event'")
    assert await app.container.relay.drain() == 0
    assert await app.scalar("SELECT attempts FROM outbox_events WHERE dispatched_at IS NULL") == 1
    await app.execute("UPDATE outbox_events SET event_type='ingestion.feed_fetched'")
    app.clock.advance(timedelta(minutes=1))
    assert await app.container.relay.drain() == 2


async def test_shutdown_waits_for_inflight_fetch_then_delivers_its_events(
    app: TestApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    app.container.settings.fetch_concurrency = 1
    app.container.settings.outbox_poll_seconds = 60
    app.clock.advance(timedelta(minutes=1))
    worker = Worker(app.container)
    fetch = app.container.feeds.fetch
    original = fetch.execute

    async def stop_mid_fetch(feed_id: UUID) -> FetchReport:
        worker.stop()
        return await original(feed_id)

    monkeypatch.setattr(fetch, "execute", stop_mid_fetch)
    async with asyncio.timeout(5):
        await worker.run()
    assert await app.scalar("SELECT count(*) FROM fetch_runs") == 1
    assert await app.scalar("SELECT count(*) FROM processed_events") == 1
    assert await app.scalar("SELECT count(*) FROM outbox_events WHERE dispatched_at IS NULL") == 0


async def test_api_lifespan_runs_offline_report_from_replay_to_pdf(
    app: TestApp, migrated_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """使用实际应用生命周期，不注入执行器、模型或排版器。"""
    settings = app.container.settings.model_copy(
        update={
            "database_url": migrated_database_url,
            "edition_runner": True,
            "llm_api_key": None,
            "github_readmes": False,
        }
    )
    monkeypatch.setattr(api, "get_settings", lambda: settings)
    server = api.create_app()
    async with (
        asyncio.timeout(30),
        server.router.lifespan_context(server),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=server), base_url="http://test/api/v1/"
        ) as client,
    ):
        fetched = await client.post("admin/feeds/weibo-hot/run")
        assert fetched.json()["outcome"] == "changed"
        status = (await client.get("editorial")).json()
        assert status["model"] is None
        response = await client.post(
            "editions", json={"kind": "daily", "period": status["today"]["key"], "scope": "all"}
        )
        assert response.status_code == 202
        edition = f"editions/{response.json()['id']}"
        events = await client.get(f"{edition}/events")
        assert "event: done" in events.text
        result = (await client.get(edition)).json()
        assert result["status"] == "published"
        assert result["writer"] == "template"
        assert (await client.get(f"{edition}/report.pdf")).content.startswith(b"%PDF-")
        assert (await client.get(f"{edition}/cover.png")).content.startswith(b"\x89PNG")
