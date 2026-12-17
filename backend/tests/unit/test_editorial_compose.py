"""撰稿的测试：模型写、规则校对、带着问题清单重写、抢救、降级为模板撰写。

模型换成按脚本作答的 ScriptedModel，逐条覆盖设计文档 6.5 节「校对」一段描述的路径：
  通过 → 发表；必须改 → 重写（至多 2 次）；只剩提醒 → 重写一次，仍有就照发并记下；
  仍不合格 → 抢救；抢救不了或模型调不通 → 模板。
另外覆盖给模型的材料（提示词）里必须有的东西。
"""

import json
from dataclasses import dataclass, field, replace
from datetime import timedelta
from typing import Any

import pytest

from buzzhive.editorial.adapters.llm.unconfigured import UnconfiguredModel
from buzzhive.editorial.application.compose import Composer
from buzzhive.editorial.application.ports import ChatMessage, Completion, LanguageModel
from buzzhive.editorial.application.prompts import (
    PROJECT_SYSTEM,
    PROMPT_VERSION,
    SYSTEM,
    instruction,
    render_dossier,
    repair_request,
)
from buzzhive.editorial.domain.draft import Problem, Review, Severity
from buzzhive.editorial.domain.edition import Manuscript, Usage, Writer
from buzzhive.editorial.domain.errors import ModelRejected, ModelUnavailable
from buzzhive.editorial.domain.material import Dossier
from buzzhive.editorial.domain.period import Period
from buzzhive.editorial.domain.scope import Scope, ScopeKind
from buzzhive.editorial.domain.template import compose_template
from tests.conftest import ScriptedModel
from tests.editorial_support import (
    DAY,
    TZ,
    WEEK,
    answer,
    candidate,
    dossier,
    draft_of,
    draft_payload,
    sample_dossier,
)

D10 = sample_dossier(10)
FACTS = render_dossier(D10, TZ)
UNGROUNDED = "这一段没有标注任何依据，读者无从核对它说的是哪件事，校对时应当被退回去重写"


@dataclass
class Observer:
    """记下撰稿过程：每一轮流式输出的文字、每一轮的校对结果。"""

    drafts: list[tuple[int, str]] = field(default_factory=list[tuple[int, str]])
    reviews: list[tuple[int, Review]] = field(default_factory=list[tuple[int, Review]])

    def drafting(self, round_no: int, text: str) -> None:
        self.drafts.append((round_no, text))

    async def reviewed(self, round_no: int, outcome: Review) -> None:
        self.reviews.append((round_no, outcome))


async def write(
    model: LanguageModel,
    material: Dossier = D10,
    *,
    daily_notes: dict[str, tuple[str, str]] | None = None,
) -> tuple[Manuscript, Observer]:
    observer = Observer()
    composer = Composer(model=model, tz=TZ, max_tokens=4000)
    return await composer.write(material, observer, daily_notes=daily_notes), observer


def with_warning(number: str = "4321") -> dict[str, Any]:
    """一份只有「提醒」级问题的稿件：导语里有一个素材里没有的数字。"""
    payload = draft_payload()
    payload["lead"] = (
        f"据说这件事牵涉 {number} 人，几件事同时出现在不止一个平台，"
        "热度也一直维持在高位，下面按话题分开来讲。[S1][S2]"
    )
    return payload


def with_error() -> dict[str, Any]:
    """一份有「必须改」问题的稿件：第二栏的正文没有编号，第一栏完好。"""
    payload = draft_payload()
    payload["sections"][1]["paragraphs"] = [UNGROUNDED]
    return payload


# ---------------------------------------------------------------- 一次通过


async def test_a_good_first_answer_is_published_as_written() -> None:
    model = ScriptedModel(answer())

    manuscript, observer = await write(model)

    assert manuscript.writer is Writer.MODEL
    assert manuscript.model == "scripted-model"
    assert manuscript.prompt_version == PROMPT_VERSION
    assert manuscript.draft == draft_of(draft_payload())
    assert manuscript.notes == ()
    assert manuscript.usage == Usage(
        calls=1, prompt_tokens=1200, completion_tokens=300, duration_ms=40
    )
    # 给模型的是系统说明加一份材料；材料就是校对时核对数字用的那份
    assert model.calls == [[ChatMessage("system", SYSTEM), ChatMessage("user", FACTS)]]
    assert model.max_tokens == [4000]
    # 流式输出的每一段都送到了旁观者那里，文字逐渐变长，最后一段是全文
    texts = [text for round_no, text in observer.drafts if round_no == 0]
    assert len(texts) >= 2
    assert all(answer().startswith(text) for text in texts)
    assert texts[-1] == answer()
    assert [(round_no, outcome.errors) for round_no, outcome in observer.reviews] == [(0, [])]


# ---------------------------------------------------------------- 重写


async def test_a_blocking_problem_is_sent_back_with_the_problem_list() -> None:
    model = ScriptedModel(answer(with_error()), answer(headline="改好之后的标题"))

    manuscript, observer = await write(model)

    assert manuscript.writer is Writer.MODEL
    assert manuscript.draft.headline == "改好之后的标题"
    assert manuscript.notes == ()
    assert manuscript.usage.calls == 2
    first, second = model.calls
    # 第二轮：原来的对话，加上模型上一次的输出，再加上问题清单
    assert second[:2] == first
    assert second[2] == ChatMessage("assistant", answer(with_error()))
    assert second[3].role == "user"
    assert "sections[1].paragraphs[0]" in second[3].content
    assert "没有标注依据" in second[3].content
    assert "截断" not in second[3].content
    assert [round_no for round_no, _ in observer.reviews] == [0, 1]
    assert observer.reviews[0][1].errors
    assert {round_no for round_no, _ in observer.drafts} == {0, 1}


async def test_a_truncated_answer_is_asked_to_be_more_compact() -> None:
    cut = Completion(
        text=answer()[:120], prompt_tokens=1, completion_tokens=6000, duration_ms=9, truncated=True
    )
    model = ScriptedModel(cut, answer())

    manuscript, _ = await write(model)

    assert manuscript.writer is Writer.MODEL
    assert "截断" in model.calls[1][3].content


async def test_errors_are_repaired_at_most_twice() -> None:
    model = ScriptedModel(answer(with_error()), answer(with_error()), answer(with_error()))

    manuscript, observer = await write(model)

    assert len(model.calls) == 3  # 初稿加两次重写，不会有第四次
    assert [round_no for round_no, _ in observer.reviews] == [0, 1, 2]
    assert manuscript.usage.calls == 3


async def test_warnings_get_exactly_one_repair_and_then_are_published_with_notes() -> None:
    model = ScriptedModel(answer(with_warning("4321")), answer(with_warning("8765")))

    manuscript, _ = await write(model)

    assert len(model.calls) == 2  # 只剩提醒时只重写一次
    assert manuscript.writer is Writer.MODEL
    published = "4321" if "4321" in manuscript.draft.lead else "8765"
    assert published in manuscript.draft.lead
    # 照发，并把提醒记进这一版的「校对提醒」
    assert any(published in note and "找不到出处" in note for note in manuscript.notes)
    assert "4321" in model.calls[1][3].content  # 重写请求里点到了这个数字


async def test_a_successful_warning_repair_gives_a_clean_draft() -> None:
    model = ScriptedModel(answer(with_warning()), answer(headline="去掉了数字的标题"))

    manuscript, _ = await write(model)

    assert manuscript.draft.headline == "去掉了数字的标题"
    assert manuscript.notes == ()


async def test_a_broken_repair_keeps_the_earlier_publishable_draft() -> None:
    model = ScriptedModel(answer(with_warning()), "这次连 JSON 都没写出来", "又一次没写出 JSON")

    manuscript, _ = await write(model)

    assert manuscript.writer is Writer.MODEL
    assert manuscript.draft == draft_of(with_warning())  # 唯一一份没有「必须改」问题的稿件
    assert any("4321" in note for note in manuscript.notes)
    assert manuscript.usage.calls == len(model.calls)


async def test_a_warning_only_draft_costs_at_most_one_repair_call() -> None:
    model = ScriptedModel(answer(with_warning()), "这次连 JSON 都没写出来", "又一次没写出 JSON")

    await write(model)

    assert len(model.calls) == 2


# ---------------------------------------------------------------- 抢救与降级


async def test_a_never_valid_answer_is_salvaged_when_enough_is_grounded() -> None:
    model = ScriptedModel(answer(with_error()), answer(with_error()), answer(with_error()))

    manuscript, _ = await write(model)

    assert manuscript.writer is Writer.MODEL
    assert "已删去没有依据的句子" in manuscript.notes[0]
    assert any("没有标注依据" in note for note in manuscript.notes[1:])
    assert [s.title for s in manuscript.draft.sections] == ["公共话题"]  # 没有依据的那一栏丢掉了
    assert UNGROUNDED not in json.dumps(manuscript.draft.sections, default=str, ensure_ascii=False)


async def test_garbage_three_times_falls_back_to_the_template() -> None:
    model = ScriptedModel("不是 JSON", "还是不是", '{"headline": "只有标题"}')

    manuscript, _ = await write(model)

    assert manuscript.writer is Writer.TEMPLATE
    assert manuscript.model is None
    assert manuscript.draft == compose_template(D10)
    assert "没有通过校对" in manuscript.notes[0]
    # 模型确实被调了三次，用量照实记下
    assert manuscript.usage == Usage(
        calls=3, prompt_tokens=3600, completion_tokens=900, duration_ms=120
    )


async def test_no_model_configured_falls_back_to_the_template() -> None:
    manuscript, observer = await write(UnconfiguredModel())

    assert manuscript.writer is Writer.TEMPLATE
    assert manuscript.model is None
    assert manuscript.draft == compose_template(D10)
    assert len(manuscript.notes) == 1
    assert "没有配置模型" in manuscript.notes[0]
    assert manuscript.usage == Usage()
    assert observer.reviews == []


@pytest.mark.parametrize(
    "error",
    [ModelUnavailable("HTTP 503：上游繁忙，共尝试 3 次"), ModelRejected("密钥无效（HTTP 401）")],
)
async def test_an_unreachable_model_falls_back_to_the_template(error: Exception) -> None:
    manuscript, _ = await write(ScriptedModel(error))

    assert manuscript.writer is Writer.TEMPLATE
    assert manuscript.draft == compose_template(D10)
    assert "模型调用失败" in manuscript.notes[0]
    assert str(error) in manuscript.notes[0]  # 原因原样带回页面
    assert manuscript.usage == Usage()


async def test_a_model_failure_mid_repair_salvages_the_earlier_draft() -> None:
    # 初稿有「必须改」的问题，重写时模型调不通：不从头来过，把初稿里有依据的部分留下
    model = ScriptedModel(answer(with_error()), ModelUnavailable("HTTP 502，共尝试 3 次"))

    manuscript, _ = await write(model)

    assert manuscript.writer is Writer.MODEL
    assert "已删去没有依据的句子" in manuscript.notes[0]
    assert any("HTTP 502" in note for note in manuscript.notes)
    assert UNGROUNDED not in json.dumps(manuscript.draft.sections, default=str, ensure_ascii=False)
    # 初稿那一次调用花掉的用量照实记下
    assert manuscript.usage.calls == 1
    assert manuscript.usage.prompt_tokens > 0


async def test_a_model_failure_while_polishing_keeps_the_publishable_draft() -> None:
    # 初稿只有「提醒」，已经发得出去；润色那一次调不通，照发初稿，不退回模板
    model = ScriptedModel(answer(with_warning()), ModelUnavailable("HTTP 503，共尝试 3 次"))

    manuscript, _ = await write(model)

    assert manuscript.writer is Writer.MODEL
    assert manuscript.usage.calls == 1
    assert "重写时模型调用失败" in manuscript.notes[0]
    assert "HTTP 503" in manuscript.notes[0]


async def test_usage_of_earlier_rounds_is_kept_when_nothing_can_be_salvaged() -> None:
    # 初稿不是 JSON、救不回来，重写时模型又调不通：退回模板，但花掉的那一次要记下
    model = ScriptedModel("不是 JSON", ModelUnavailable("HTTP 502，共尝试 3 次"))

    manuscript, _ = await write(model)

    assert manuscript.writer is Writer.TEMPLATE
    assert manuscript.draft == compose_template(D10)
    assert "HTTP 502" in manuscript.notes[0]
    assert manuscript.usage.calls == 1


async def test_an_unexpected_exception_is_not_swallowed() -> None:
    # 只有模型的错误才降级；程序自身的错误交给上层（任务会被放回队列重试）
    with pytest.raises(RuntimeError, match="适配器里的意外"):
        await write(ScriptedModel(RuntimeError("适配器里的意外")))


async def test_weekly_material_includes_published_dailies_for_the_model() -> None:
    weekly = sample_dossier(12, period=WEEK)
    model = ScriptedModel(answer())

    await write(model, weekly, daily_notes={"2026-12-08": ("周二的日报标题", "周二的导语。")})

    material = model.calls[0][1].content
    assert "# 逐日脉络" in material
    assert "当天的日报：《周二的日报标题》周二的导语。" in material


# ---------------------------------------------------------------- GitHub 项目导读


def github(period: Period = DAY) -> Dossier:
    first = candidate("team/map", "github", excerpt="Draw maps from CSV files.", rank=2)
    return dossier(
        [
            replace(first, appearances=(replace(first.lead, language="Rust", heat=1234),)),
            candidate("team/books", "github", excerpt="A collection of 52 free books."),
            candidate("team/unknown", "github"),
        ],
        scope=Scope.parse("source:github"),
        scope_label="GitHub",
        period=period,
    )


@pytest.mark.parametrize(("period", "board"), [(DAY, "日榜"), (WEEK, "周榜")])
async def test_github_explains_each_repository_in_ranking_order(period: Period, board: str) -> None:
    model = ScriptedModel(
        answer(
            {
                "projects": {
                    "S2": "收录了 52 本免费图书。",
                    "S1": "把 CSV 数据绘成地图。",
                    "S3": "编造的功能",
                    "S90": "不存在的仓库",
                }
            }
        )
    )
    material = github(period)
    manuscript, _ = await write(model, material, daily_notes={DAY.key: ("日榜项目", "不要混入")})
    system, prompt = model.calls[0]
    assert system.content == PROJECT_SYSTEM
    assert f"GitHub Trending {board}" in prompt.content
    assert period.label in prompt.content
    assert "Draw maps from CSV files." in prompt.content
    assert "日榜项目" not in prompt.content
    assert "跨平台" not in prompt.content
    assert manuscript.writer is Writer.MODEL
    draft = manuscript.draft
    assert draft.refs == ["S1", "S2", "S3"]
    assert [s.title for s in draft.sections] == [m.story.title for m in material.materials]
    first, second, missing = draft.sections
    assert first.kicker == f"Rust · {board}最高第 2 名 · 新增 Star 峰值 1,234"
    assert first.paragraphs == ("把 CSV 数据绘成地图[S1]。",)
    assert second.paragraphs == ("收录了 52 本免费图书[S2]。",)
    assert "Star" not in second.kicker
    assert "无法确认具体用途" in missing.paragraphs[0]
    assert draft.watch == ()


async def test_github_repairs_omissions_and_checks_numbers_against_one_repository() -> None:
    model = ScriptedModel(
        answer({"projects": {"S1": "能绘制 52 张地图。"}}),
        answer({"projects": {"S1": "把 CSV 数据绘成地图。", "S2": "带有其他项目的引用[S1]"}}),
        ModelUnavailable("HTTP 503"),
    )
    manuscript, observer = await write(model, github())
    assert "projects.S1" in model.calls[1][-1].content
    assert "projects.S2" in model.calls[1][-1].content
    assert observer.reviews[0][1].errors
    assert manuscript.writer is Writer.MODEL
    first, second, _ = manuscript.draft.sections
    assert first.paragraphs == ("把 CSV 数据绘成地图[S1]。",)
    assert second.paragraphs == ("仓库简介原文：A collection of 52 free books.[S2]",)


async def test_github_never_publishes_a_generic_article_even_after_repairs() -> None:
    material = github()
    for model in (ScriptedModel(answer(), answer(), answer()), UnconfiguredModel()):
        manuscript, _ = await write(model, material)
        assert manuscript.writer is Writer.TEMPLATE
        assert manuscript.draft == compose_template(material)
        assert "Draw maps from CSV files." in manuscript.draft.sections[0].paragraphs[0]
        assert manuscript.draft.sections[2].refs == ["S3"]


async def test_github_rejects_repeated_boilerplate_but_accepts_insufficient_evidence() -> None:
    repeated = "开发者对这一领域的关注持续升温。"
    model = ScriptedModel(
        answer({"projects": {"S1": repeated, "S2": repeated}}),
        answer({"projects": {"S1": "把 CSV 数据绘成地图。", "S2": None}}),
    )
    manuscript, _ = await write(model, github())
    assert "重复" in model.calls[1][-1].content
    assert manuscript.draft.sections[0].paragraphs == ("把 CSV 数据绘成地图[S1]。",)
    assert "仓库简介原文" in manuscript.draft.sections[1].paragraphs[0]


async def test_github_skips_the_model_when_no_description_is_available() -> None:
    material = dossier([candidate("owner/empty", "github")], scope=Scope.parse("source:github"))
    manuscript, _ = await write(ScriptedModel(), material)
    assert manuscript.usage.calls == 0
    assert "未提供仓库简介" in manuscript.draft.sections[0].paragraphs[0]


async def test_github_readme_supports_the_lead_examples_and_caveats_without_an_excerpt() -> None:
    source = github()
    last = replace(source.materials[-1], readme="Generate SVG maps from a table of 32 cities.")
    material = replace(source, materials=(*source.materials[:-1], last))
    payload = {
        "headline": "把城市表格画成地图",
        "lead": "这款工具能把 32 座城市画在地图上。[S3]",
        "highlights": ["从表格出发可以看这两个工具。[S1][S3]"],
        "projects": {
            "S1": "把 CSV 数据绘成地图。",
            "S2": None,
            "S3": {
                "title": "把城市表格转为地图",
                "purpose": "读取 32 座城市的表格并生成 SVG 地图。",
                "example": "比如拿自己的城市表绘制一张地图。",
                "caveat": "需要先核对输入表格的格式。",
            },
        },
    }
    bad = {**payload, "highlights": ["这个项目里有 52 本书。[S3]", "引用错了。[S9]"]}
    model = ScriptedModel(answer(bad), answer(payload))
    manuscript, observer = await write(model, material)
    assert len(observer.reviews[0][1].warnings) == 2
    assert "Generate SVG maps" in model.calls[0][1].content
    assert manuscript.draft.headline == payload["headline"]
    assert manuscript.draft.lead == payload["lead"]
    assert manuscript.draft.highlights == ("从表格出发可以看这两个工具。[S1][S3]",)
    section = manuscript.draft.sections[-1]
    assert section.title == "team/unknown"
    assert section.kicker == "把城市表格转为地图"
    assert section.refs == ["S3"]
    assert section.paragraphs[1].startswith("场景：")
    assert section.paragraphs[2].startswith("留意：")


# ---------------------------------------------------------------- 给模型的材料


def test_render_dossier_lists_every_material_and_the_scope_and_period() -> None:
    assert all(f"[{ref}]" in FACTS for ref in D10.refs)
    assert "范围：全网" in FACTS
    assert DAY.label in FACTS
    assert "还没结束，素材截至 12月11日 16:00" in FACTS
    assert "摘要：共有 12345 人参与讨论" in FACTS  # 平台自带的摘要
    assert "微博热榜 最高第 1 名：事件甲的标题" in FACTS
    assert "新浪财经 快讯" in FACTS  # 快讯没有位次
    # 外来文字放在明确标出的材料区里
    assert "<素材>" in FACTS
    assert "</素材>" in FACTS
    assert "逐日脉络" not in FACTS  # 日报没有逐日脉络


def test_render_dossier_marks_a_finished_period_as_final() -> None:
    final = sample_dossier(3, period=DAY)
    final = dossier(
        [m.story for m in final.materials], period=DAY, now=DAY.end + timedelta(hours=8)
    )
    assert "已经结束" in render_dossier(final, TZ)


def test_render_dossier_clips_long_titles_and_lists_at_most_five_platforms() -> None:
    long_title = "很长的标题" * 30
    crowded = candidate(
        long_title, "weibo", "zhihu", "baidu", "github", "v2ex", "hackernews", "wallstreetcn"
    )
    text = render_dossier(dossier([crowded]), TZ)

    assert long_title not in text
    assert "…" in text
    assert "另有 2 条相近的条目" in text
    assert "7 个平台" in text


def test_weekly_dossier_has_a_daily_thread_even_without_dailies() -> None:
    weekly = sample_dossier(5, period=WEEK)
    text = render_dossier(weekly, TZ)
    assert "# 逐日脉络" in text
    assert "这一天新出现" in text
    assert "当天的日报" not in text


@pytest.mark.parametrize(
    ("scope", "label", "phrase"),
    [
        (Scope.all(), "全网", "范围是全网"),
        (Scope(ScopeKind.CATEGORY, "tech"), "技术", "技术领域的几个平台"),
        (Scope(ScopeKind.SOURCE, "weibo"), "微博", "范围只有微博一个平台"),
    ],
)
def test_instruction_depends_on_the_scope(scope: Scope, label: str, phrase: str) -> None:
    text = instruction(sample_dossier(3, scope=scope, scope_label=label))
    assert phrase in text
    assert "这是日报" in text
    assert "这是周报" in instruction(sample_dossier(3, period=WEEK))


def test_repair_request_lists_the_problems() -> None:
    problems = [
        Problem(Severity.ERROR, "sections[1].paragraphs[0]", "没有标注依据的素材编号"),
        Problem(Severity.WARNING, "lead", "数字 4321 在素材里找不到出处"),
        *(Problem(Severity.ERROR, f"highlights[{i}]", "编号 S99 不在素材里") for i in range(30)),
    ]

    text = repair_request(problems, truncated=False)

    assert "sections[1].paragraphs[0]：没有标注依据的素材编号" in text
    assert "lead：数字 4321 在素材里找不到出处" in text
    assert "JSON" in text
    assert "截断" not in text
    assert text.count("\n- ") <= 20  # 清单不会无限长
    assert "截断" in repair_request(problems[:1], truncated=True)
