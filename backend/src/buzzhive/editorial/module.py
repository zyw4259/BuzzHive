"""解读模块。只有实际执行生成任务时才需要排版器和模型连接。"""

import logging
from contextlib import AsyncExitStack
from functools import cached_property
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncEngine

from buzzhive.content.facade import ListWindowStories, WindowQuery
from buzzhive.editorial.adapters.content_gateway import ContentStorySource
from buzzhive.editorial.adapters.github_readmes import GitHubReadmes
from buzzhive.editorial.adapters.llm.openai_compatible import OpenAICompatibleModel
from buzzhive.editorial.adapters.llm.unconfigured import UnconfiguredModel
from buzzhive.editorial.adapters.persistence.repositories import (
    SqlEditionQuery,
    SqlEditorialUnitOfWork,
    SqlProgressBoard,
)
from buzzhive.editorial.adapters.report.typst_renderer import TypstReportRenderer
from buzzhive.editorial.application.compose import Composer
from buzzhive.editorial.application.ports import (
    EditionQuery,
    LanguageModel,
    ReportRenderer,
    StorySource,
)
from buzzhive.editorial.application.request_edition import (
    BrowseShelf,
    ClaimEdition,
    RequestEdition,
)
from buzzhive.editorial.application.run_edition import DEFAULT_LEASE, RunEdition
from buzzhive.platform.settings import Settings
from buzzhive.shared.clock import Clock

log = logging.getLogger(__name__)


class Editorial:
    def __init__(
        self,
        engine: AsyncEngine,
        settings: Settings,
        clock: Clock,
        resources: AsyncExitStack,
        window_stories: ListWindowStories,
        windows: WindowQuery,
        *,
        model: LanguageModel | None = None,
        renderer: ReportRenderer | None = None,
    ) -> None:
        self._engine = engine
        self._settings = settings
        self._resources = resources
        self._model = model
        self._renderer = renderer
        self.clock = clock
        self.tz = ZoneInfo(settings.editorial_timezone)
        self.stories: StorySource = ContentStorySource(window_stories, windows, self.tz)
        self.editions: EditionQuery = SqlEditionQuery(engine)
        self.request = RequestEdition(
            uow_factory=self._uow,
            stories=self.stories,
            clock=clock,
            tz=self.tz,
            daily_limit=settings.editorial_daily_limit,
        )
        self.claim = ClaimEdition(uow_factory=self._uow, clock=clock, lease=DEFAULT_LEASE)
        self.browse = BrowseShelf(
            stories=self.stories, queries=self.editions, clock=clock, tz=self.tz
        )

    def _uow(self) -> SqlEditorialUnitOfWork:
        return SqlEditorialUnitOfWork(self._engine)

    @property
    def model_name(self) -> str | None:
        if self._model is not None:
            return self._model.name or None
        return self._settings.llm_model.strip() if self._settings.llm_key else None

    @cached_property
    def run(self) -> RunEdition:
        settings = self._settings
        renderer = self._renderer or _build_renderer(settings)
        model = self._model or _build_model(settings, self._resources)
        return RunEdition(
            uow_factory=self._uow,
            stories=self.stories,
            composer=Composer(model=model, tz=self.tz, max_tokens=settings.llm_max_output_tokens),
            renderer=renderer,
            progress=SqlProgressBoard(self._engine, self.clock),
            queries=self.editions,
            clock=self.clock,
            tz=self.tz,
            model_name=model.name or None,
            project_documents=GitHubReadmes(settings.http_user_agent)
            if settings.github_readmes and settings.http_mode == "live" and model.name
            else None,
        )


def _build_renderer(settings: Settings) -> ReportRenderer:
    dirs = [Path(item.strip()) for item in settings.report_font_dirs.split(",") if item.strip()]
    renderer = TypstReportRenderer(font_paths=dirs)
    if renderer.missing_fonts():
        log.warning(
            "这台机器上没有找到中文字体，报告里的中文会显示成方框。"
            "把字体文件放进一个目录，并设置 BUZZHIVE_REPORT_FONT_DIRS 指向它"
        )
    return renderer


def _build_model(settings: Settings, resources: AsyncExitStack) -> LanguageModel:
    key = settings.llm_key
    if key is None:
        return UnconfiguredModel()
    model = OpenAICompatibleModel(
        base_url=settings.llm_base_url.strip(),
        api_key=key,
        model=settings.llm_model.strip(),
        temperature=settings.llm_temperature,
        idle_timeout=settings.llm_idle_timeout_seconds,
        total_timeout=settings.llm_total_timeout_seconds,
        max_attempts=settings.llm_max_attempts,
        extra_headers=settings.llm_extra_headers,
        reasoning_effort=settings.llm_reasoning_effort,
    )
    resources.push_async_callback(model.aclose)
    return model
