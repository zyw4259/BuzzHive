"""撰稿：让模型写，校对，不行就让它改，再不行就降级（设计文档 6.5 节）。

这一步永远交得出一份稿件：
  模型写的通过了校对            → 用它
  有问题                        → 带着问题清单让模型重写，至多 max_repairs 次
  重写之后仍有「必须改」的问题  → 抢救：删掉没有依据的句子，剩下的够用就用
  抢救不了，或者模型调不通      → 用规则模板写一份简版
"""

import logging
from collections.abc import Mapping, Sequence
from typing import Protocol
from zoneinfo import ZoneInfo

from buzzhive.editorial.application.ports import ChatMessage, LanguageModel
from buzzhive.editorial.application.prompts import (
    PROJECT_SYSTEM,
    PROMPT_VERSION,
    SYSTEM,
    render_dossier,
    repair_request,
)
from buzzhive.editorial.domain.draft import (
    Draft,
    Problem,
    Review,
    extract_json,
    review,
    salvage,
)
from buzzhive.editorial.domain.edition import Manuscript, Usage, Writer
from buzzhive.editorial.domain.errors import ModelError, ModelNotConfigured
from buzzhive.editorial.domain.material import Dossier
from buzzhive.editorial.domain.projects import review_projects
from buzzhive.editorial.domain.template import compose_template

log = logging.getLogger(__name__)


class WritingObserver(Protocol):
    """撰稿过程的旁观者：用来把进度送到页面上。"""

    def drafting(self, round_no: int, text: str) -> None:
        """模型正在写：round_no 是第几轮（0 是初稿），text 是这一轮到目前为止的全文。"""
        ...

    async def reviewed(self, round_no: int, outcome: Review) -> None:
        """一轮写完并校对过了。"""
        ...


class Composer:
    def __init__(
        self,
        *,
        model: LanguageModel,
        tz: ZoneInfo,
        max_repairs: int = 2,
        max_tokens: int = 6000,
    ) -> None:
        self._model = model
        self._tz = tz
        self._max_repairs = max_repairs
        self._max_tokens = max_tokens

    async def write(
        self,
        dossier: Dossier,
        observer: WritingObserver,
        *,
        daily_notes: Mapping[str, tuple[str, str]] | None = None,
    ) -> Manuscript:
        if dossier.scope.is_project_guide and not any(
            m.readme or (m.story.lead.excerpt or "").strip() for m in dossier.materials
        ):
            return self._by_template(dossier, "榜单没有提供仓库简介", Usage())
        facts = render_dossier(dossier, self._tz, daily_notes=daily_notes)
        try:
            return await self._by_model(dossier, facts, observer)
        except ModelNotConfigured:
            reason = "还没有配置模型"
        except ModelError as exc:
            log.warning("模型调用失败，降级为模板撰写：%s", exc)
            reason = f"模型调用失败：{exc}"
        except _Unusable as exc:
            log.warning("模型的输出不可用，降级为模板撰写：%s", exc)
            reason = f"模型的输出没有通过校对：{exc}"
            return self._by_template(dossier, reason, exc.usage)
        return self._by_template(dossier, reason, Usage())

    async def _by_model(
        self, dossier: Dossier, facts: str, observer: WritingObserver
    ) -> Manuscript:
        projects = dossier.scope.is_project_guide
        system = PROJECT_SYSTEM if projects else SYSTEM
        opening = [ChatMessage("system", system), ChatMessage("user", facts)]
        messages = opening
        usage = Usage()
        best: Review | None = None
        raw: object | None = None
        outcome: Review | None = None

        failure: ModelError | None = None

        for round_no in range(self._max_repairs + 1):
            try:
                completion = await self._model.complete(
                    messages,
                    max_tokens=self._max_tokens,
                    on_text=lambda text, round_no=round_no: observer.drafting(round_no, text),
                )
            except ModelError as exc:
                if round_no == 0:
                    raise  # 一个字都没拿到：交给上面降级
                # 重写途中调不通：前几轮的稿子和用量都还在，用手里最好的，不从头来过
                log.warning("重写时模型调用失败，改用已有的稿件：%s", exc)
                failure = exc
                break
            usage = usage.add(
                prompt_tokens=completion.prompt_tokens,
                completion_tokens=completion.completion_tokens,
                duration_ms=completion.duration_ms,
            )
            raw = extract_json(completion.text)
            outcome = (
                review_projects(raw, dossier)
                if projects
                else review(raw, refs=dossier.refs, facts=facts)
            )
            await observer.reviewed(round_no, outcome)

            if outcome.draft is not None and (
                best is None or len(outcome.warnings) < len(best.warnings)
            ):
                best = outcome
            if outcome.notes:
                # 长度超出建议范围不让模型改，只记下来：调提示词时看这里
                log.info(
                    "第 %d 轮的长度备注：%s",
                    round_no,
                    "；".join(str(problem) for problem in outcome.notes[:8]),
                )
            # 还没有一份发得出去的稿子时，有「必须改」的问题就接着改；
            # 手里已经有能发的了，只在初稿带着「提醒」时让模型再润色一次，此外不再花钱
            again = best is None or (round_no == 0 and bool(outcome.warnings))
            if not again or round_no == self._max_repairs:
                break
            messages = [
                *opening,
                ChatMessage("assistant", completion.text),
                ChatMessage(
                    "user",
                    repair_request(
                        [*outcome.errors, *outcome.warnings], truncated=completion.truncated
                    ),
                ),
            ]

        interrupted = () if failure is None else (f"重写时模型调用失败，用的是上一稿：{failure}",)
        if best is not None and best.draft is not None:
            notes = (*interrupted, *(str(problem) for problem in best.warnings))
            return self._manuscript(best.draft, usage, notes)

        # 项目导读在逐项校对时已经保留了可用说明，不能再用通用文章替代。
        rescued = None if projects else salvage(raw, refs=dossier.refs)
        if rescued is not None:
            notes = (
                "模型的输出没有完全通过校对，已删去没有依据的句子",
                *interrupted,
                *(str(problem) for problem in _first(outcome, 5)),
            )
            return self._manuscript(rescued, usage, notes)
        problems = "；".join(str(problem) for problem in _first(outcome, 3))
        if failure is not None:
            problems = f"{problems or '输出不是合法的 JSON'}；重写时模型调用失败：{failure}"
        raise _Unusable(problems, usage)

    def _manuscript(self, draft: Draft, usage: Usage, notes: tuple[str, ...]) -> Manuscript:
        return Manuscript(
            draft=draft,
            writer=Writer.MODEL,
            model=self._model.name,
            prompt_version=PROMPT_VERSION,
            usage=usage,
            notes=notes,
        )

    def _by_template(self, dossier: Dossier, reason: str, usage: Usage) -> Manuscript:
        return Manuscript(
            draft=compose_template(dossier),
            writer=Writer.TEMPLATE,
            model=None,
            prompt_version=PROMPT_VERSION,
            usage=usage,
            notes=(reason,),
        )


class _Unusable(Exception):
    """模型答了，但改了几次、抢救之后仍然用不了。"""

    def __init__(self, message: str, usage: Usage) -> None:
        super().__init__(message or "输出不是合法的 JSON")
        self.usage = usage


def _first(outcome: Review | None, count: int) -> Sequence[Problem]:
    return [] if outcome is None else outcome.errors[:count]
