"""命令行的冒烟测试：不需要数据库的几个命令能正常运行并输出预期内容。"""

import json
from pathlib import Path

import pytest

from buzzhive.entrypoints.cli import main
from buzzhive.platform.settings import get_settings

CASSETTES = Path(__file__).parent.parent / "fixtures" / "cassettes"


@pytest.fixture(autouse=True)
def replay_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BUZZHIVE_HTTP_MODE", "replay")
    monkeypatch.setenv("BUZZHIVE_CASSETTE_DIR", str(CASSETTES))
    monkeypatch.setenv("BUZZHIVE_LOG_LEVEL", "WARNING")
    get_settings.cache_clear()


def test_sources_lists_the_catalog(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["sources"]) == 0
    out = capsys.readouterr().out
    assert "weibo-hot" in out
    assert "github-trending-daily" in out
    assert "linuxdo-develop" in out
    assert "共 15 个数据源，28 个 Feed" in out


def test_preview_prints_a_ranked_table(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["preview", "zhihu-hot", "--limit", "3"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("知乎热榜（zhihu-hot），共 30 条")
    rows = [line for line in lines if line[:1].isdigit()]
    assert [row.split()[0] for row in rows] == ["1", "2", "3"]
    assert "万" in rows[0]  # 热度按「万」显示


def test_preview_reports_failure_with_exit_code(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("BUZZHIVE_CASSETTE_DIR", str(tmp_path))  # 一个没有任何录像的目录
    get_settings.cache_clear()
    assert main(["preview", "zhihu-hot"]) == 1
    assert "抓取失败：SourceUnavailable" in capsys.readouterr().err


def test_openapi_prints_the_api_definition_without_a_database(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["openapi"]) == 0
    spec = json.loads(capsys.readouterr().out)
    assert spec["info"]["title"] == "BuzzHive"
    assert {"/api/v1/wall", "/api/v1/timeline", "/api/v1/search"} <= set(spec["paths"])
