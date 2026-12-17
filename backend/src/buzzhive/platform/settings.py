"""运行配置：全部来自环境变量（前缀 BUZZHIVE_），启动时校验。"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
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

    # 大模型（「解读」用）。走 OpenAI 兼容的 /chat/completions 接口，换一家只改这三项。
    # 不填 llm_api_key 时系统照常运行，解读退回按规则生成的简版。
    llm_base_url: str = "https://api.deepseek.com/v1"  # 写到 /v1 这一级
    llm_api_key: SecretStr | None = None
    llm_model: str = "deepseek-flash"
    # 服务商要求的附加请求头（JSON 对象）。有的中转只放行特定的 User-Agent。值可能是私密的，不进日志
    llm_extra_headers: dict[str, str] = Field(default_factory=dict, repr=False)
    # 推理强度（low / medium / high）。留空不传，用服务商的默认值；对方不认这个参数时自动去掉
    llm_reasoning_effort: str | None = None
    llm_temperature: float = Field(default=0.4, ge=0, le=2)
    # 一次输出的上限。会先思考再作答的模型（如 deepseek-flash）把思考也算在输出里：
    # 一篇周报的正文约三千 token，思考约四千，上限太低正文会被截断、白白重写一次
    llm_max_output_tokens: int = Field(default=16000, ge=500)
    llm_idle_timeout_seconds: float = Field(default=90.0, gt=0)  # 相邻两段数据之间至多等多久
    llm_total_timeout_seconds: float = Field(default=300.0, gt=0)  # 一次调用至多多久
    llm_max_attempts: int = Field(default=3, ge=1)

    # 解读（日报、周报）
    editorial_timezone: str = "Asia/Shanghai"  # 按这个时区切「一天」「一周」
    editorial_daily_limit: int = Field(default=60, ge=1)  # 24 小时内至多手动生成几版
    github_readmes: bool = True  # 仅在生成 GitHub 项目解读时取公开 README 摘录
    editorial_concurrency: int = Field(default=2, ge=1)  # 一个进程同时生成几版
    # 接口进程里是否也运行刊期执行器。演示时常常只开接口进程，所以默认打开；
    # 与 worker 里的执行器同时运行也不会重复领取。
    edition_runner: bool = True
    # 排报告（PDF）时额外去哪些目录找字体，逗号分隔。macOS 自带中文字体，不用填；
    # 没装中文字体的机器（多数 Linux 服务器）把字体文件放进一个目录，在这里指给它。
    report_font_dirs: str = ""

    log_level: str = "INFO"
    display_timezone: str = "Asia/Shanghai"  # 命令行展示时间用的时区

    @property
    def llm_key(self) -> str | None:
        """模型的密钥。没有配置（或留空）时为 None。"""
        key = self.llm_api_key.get_secret_value().strip() if self.llm_api_key else ""
        return key if key and self.llm_base_url.strip() and self.llm_model.strip() else None


@lru_cache
def get_settings() -> Settings:
    return Settings()
