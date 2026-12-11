"""运行配置：全部来自环境变量（前缀 BUZZHIVE_），启动时校验。"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# 仓库根目录：本文件在 backend/src/buzzhive/platform/ 下，往上数四层
_REPO_ROOT = Path(__file__).resolve().parents[4]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="BUZZHIVE_", env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://buzzhive:buzzhive@localhost:5432/buzzhive"

    # 出站 HTTP
    http_mode: Literal["live", "replay", "record"] = "live"
    http_user_agent: str = "BuzzHive/0.1 (news aggregator; course project)"
    http_timeout_seconds: float = Field(default=15.0, gt=0)
    http_max_attempts: int = Field(default=3, ge=1)
    http_rate_per_second: float = Field(default=2.0, gt=0)  # 每个目标主机
    http_burst: int = Field(default=10, ge=1)
    cassette_dir: Path = Path("tests/fixtures/cassettes")

    # 调度与工作进程
    scheduler_tick_seconds: float = Field(default=30.0, gt=0)
    fetch_concurrency: int = Field(default=8, ge=1)
    per_source_concurrency: int = Field(default=2, ge=1)
    outbox_poll_seconds: float = Field(default=2.0, gt=0)

    # HTTP 接口。默认不用 8000：那是最常被其他本地服务占用的端口。
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8787, ge=1, le=65535)
    # 前端构建产物所在目录。里面有 index.html 时，接口进程顺带把网页一起提供出来。
    web_dir: Path = _REPO_ROOT / "frontend" / "dist"

    log_level: str = "INFO"
    display_timezone: str = "Asia/Shanghai"  # 命令行展示时间用的时区


@lru_cache
def get_settings() -> Settings:
    return Settings()
