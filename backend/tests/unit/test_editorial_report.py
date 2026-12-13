"""单元测试：把一版解读整理成可排版的文档（editorial/domain/report.py，纯逻辑）。

版面本身由 tests/contract/test_report_renderer.py 用真的排版引擎去测。
"""

import json
from dataclasses import replace
from datetime import timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from buzzhive.editorial.domain.draft import Draft, Section
from buzzhive.editorial.domain.edition import Usage, Writer
from buzzhive.editorial.domain.material import Dossier
from buzzhive.editorial.domain.period import EditionKind
from buzzhive.editorial.domain.report import (
    HOT_LIMIT,
    MAX_PLACES,
    ReportDocument,
    Run,
    build_report,
    file_name,
    format_hours,
    runs,
    tidy,
)
from tests.editorial_support import (
    DAY,
    NOW,
    TZ,
    WEEK,
    appearance,
    candidate,
    dossier,
    draft_of,
    draft_payload,
    sample_dossier,
)

USAGE = Usage(calls=2, prompt_tokens=9842, completion_tokens=2310, duration_ms=47_400)


def document(
    material: Dossier | None = None,
    *,
    draft: Draft | None = None,
    writer: Writer = Writer.MODEL,
    model: str | None = "some-model",
    usage: Usage = USAGE,
    notes: tuple[str, ...] = (),
    revision: int = 1,
) -> ReportDocument:
    material = material or sample_dossier(6)
    return build_report(
        scope_label=material.scope_label,
        period=material.period,
        revision=revision,
        final=material.final,
        cutoff=material.cutoff,
        published_at=NOW + timedelta(minutes=1),
        draft=draft or draft_of(draft_payload()),
        materials=material.materials,
        stats=material.stats,
        writer=writer,
        model=model,
        usage=usage,
        notes=notes,
        tz=TZ,
    )


# ---------------------------------------------------------------- 文字


@pytest.mark.parametrize(
    ("raw", "tidied"),
    [
        ("共出现 1308 件事，其中 79 件", "共出现1308件事，其中79件"),
        ("GPT-6.3 Astra 同时登上", "GPT-6.3 Astra同时登上"),  # 西文单词之间的空格留着
        (
            "1.5 亿养老金账户 为什么大多躺平了",
            "1.5亿养老金账户 为什么大多躺平了",
        ),  # 汉字之间的也留着
        ("涨 3% 以上", "涨3%以上"),
        ("  多余的\n 空白  ", "多余的 空白"),
        ("没有要改的地方", "没有要改的地方"),
    ],
)
def test_tidy_drops_the_spaces_the_typesetter_adds_itself(raw: str, tidied: str) -> None:
    assert tidy(raw) == tidied


def test_runs_split_prose_into_text_and_citations() -> None:
    assert runs("上了热搜[S1][S14]。后续再看") == (
        Run(text="上了热搜"),
        Run(ref="S1", number="1"),
        Run(ref="S14", number="14"),
        Run(text="。后续再看"),
    )
    assert runs("[S2]开头就是编号") == (Run(ref="S2", number="2"), Run(text="开头就是编号"))
    assert runs("没有编号的一句话") == (Run(text="没有编号的一句话"),)
    assert runs("") == ()
    # 不是素材编号的方括号原样留着
    assert runs("标题里的[图]和[S]都不是编号") == (Run(text="标题里的[图]和[S]都不是编号"),)


@given(st.text(max_size=200))
def test_runs_never_lose_or_invent_text(text: str) -> None:
    pieces = runs(text)
    rebuilt = "".join(f"[{piece.ref}]" if piece.ref else piece.text for piece in pieces)
    assert rebuilt == tidy(text)
    assert all(bool(piece.ref) != bool(piece.text) for piece in pieces)  # 要么文字要么编号


@pytest.mark.parametrize(
    ("hours", "text"),
    [
        (0.0, ""),
        (0.4, ""),
        (0.5, "在榜0.5小时"),
        (9.46, "在榜9.5小时"),
        (12.0, "在榜12小时"),
        (47.9, "在榜47.9小时"),
        (48.0, "在榜2天"),
        (130.0, "在榜5天"),
    ],
)
def test_format_hours(hours: float, text: str) -> None:
    assert format_hours(hours) == text


def test_file_name_is_safe_on_every_file_system() -> None:
    assert (
        file_name("全网", EditionKind.DAILY, "2026-12-12", 1)
        == "BuzzHive-全网日报-2026-12-12-v1.pdf"
    )
    assert file_name("Hacker News", EditionKind.WEEKLY, "2026-W50", 3) == (
        "BuzzHive-Hacker-News周报-2026-W50-v3.pdf"
    )
    assert "/" not in file_name("A/B: C?", EditionKind.DAILY, "2026-12-12", 1)


# ---------------------------------------------------------------- 文档


def test_the_document_carries_everything_the_page_needs() -> None:
    material = sample_dossier(6)
    doc = document(material, notes=("第二栏的一个数字在素材里找不到",))

    assert (doc.brand, doc.title, doc.scope) == ("BuzzHive", "全网日报", "全网")
    assert (doc.kind, doc.kind_label, doc.period_key) == ("daily", "日报", "2026-12-11")
    assert (doc.issue, doc.span, doc.year) == ("12-11", "12月11日 星期五", "2026")
    assert doc.issue_label == ""  # 日报的日期已经在 span 里，不另起一个期号
    # 当地 16:00 生成，这一天还没过完：未定稿，素材截至那一刻
    assert (doc.final, doc.cutoff, doc.published) == (
        False,
        "12月11日 16:00",
        "2026年12月11日 16:01",
    )
    assert doc.stamp == int((NOW + timedelta(minutes=1)).timestamp())
    assert (doc.by_model, doc.writer, doc.reason) == (True, "some-model", "")
    assert (doc.calls, doc.prompt_tokens, doc.completion_tokens, doc.seconds) == (2, 9842, 2310, 47)
    assert doc.notes == ("第二栏的一个数字在素材里找不到",)

    assert doc.headline == "几件大事同时在多个平台发酵"
    assert doc.lead[-2:] == (Run(ref="S1", number="1"), Run(ref="S2", number="2"))
    assert len(doc.highlights) == 3
    assert [(s.title, s.refs) for s in doc.sections] == [
        ("公共话题", ("S1", "S2")),
        ("圈内讨论", ("S3",)),
    ]
    assert len(doc.watch) == 1

    assert [m.ref for m in doc.materials] == ["S1", "S2", "S3", "S4", "S5", "S6"]
    assert [m.cited for m in doc.materials] == [True, True, True, False, False, False]
    assert (doc.stats.sources, doc.stats.stories, doc.stats.selected) == (
        material.stats.sources,
        material.stats.stories,
        6,
    )


def test_a_weekly_document_is_labelled_by_week() -> None:
    doc = document(sample_dossier(4, period=WEEK))

    assert (doc.title, doc.kind_label, doc.period_key) == ("全网周报", "周报", "2026-W50")
    assert (doc.issue, doc.issue_label, doc.span) == ("W50", "第50周", "12月7日—12月13日")
    assert [bar.label for bar in doc.stats.bars] == list("一二三四五六日")
    assert doc.stats.bar_unit == "天"


def test_the_scope_label_names_the_report() -> None:
    material = sample_dossier(3, scope_label="微博")
    assert document(material).title == "微博日报"


def test_a_template_edition_explains_why_no_model_wrote_it() -> None:
    plain = document(writer=Writer.TEMPLATE, model=None, usage=Usage(), notes=("还没有配置模型",))
    assert (plain.by_model, plain.writer, plain.reason) == (False, "规则模板", "还没有配置模型")
    assert plain.notes == ()  # 原因单独放在正文前面，不算校对提醒

    failed = document(
        writer=Writer.TEMPLATE, model=None, usage=Usage(), notes=("模型调用失败：HTTP 503",)
    )
    assert failed.reason == "模型调用失败：HTTP 503"
    assert document(writer=Writer.TEMPLATE, model=None, usage=Usage()).reason == "还没有配置模型"


def test_a_material_lists_its_best_place_on_each_platform() -> None:
    story = candidate("同一件事", "weibo", "zhihu", "baidu", hours=9.46)
    doubled = replace(
        story,
        appearances=(
            *story.appearances,
            appearance("weibo", "同一件事的另一条", rank=30),  # 同一个平台的第二条：不重复列
        ),
    )
    [item] = document(dossier([doubled])).materials

    assert (item.ref, item.number, item.title) == ("S1", "1", "同一件事")
    assert (item.standing, item.duration) == ("微博热榜 第1名，另在2个平台", "在榜9.5小时")
    assert item.summary == "微博热榜 第1名，另在2个平台 · 在榜9.5小时"
    assert [(place.source, place.where) for place in item.places] == [
        ("微博", "微博热榜 第1名"),
        ("知乎", "知乎热榜 第2名"),
        ("百度", "百度热榜 第3名"),
    ]
    assert item.places[1].title == "同一件事（知乎的说法）"
    assert (item.url, item.more) == (story.appearances[0].url, 0)


def test_a_flash_has_no_rank_and_no_time_on_the_board() -> None:
    [item] = document(dossier([candidate("一条快讯", "wallstreetcn")])).materials

    assert (item.standing, item.duration) == ("华尔街见闻 快讯", "")
    assert item.summary == "华尔街见闻 快讯"
    assert item.places[0].where == "华尔街见闻 快讯"


def test_only_the_first_places_are_listed_and_the_rest_counted() -> None:
    slugs = ("weibo", "zhihu", "baidu", "github", "v2ex", "hackernews", "sina-finance")
    [item] = document(dossier([candidate("到处都在说的事", *slugs)])).materials

    assert len(item.places) == MAX_PLACES
    assert item.more == len(slugs) - MAX_PLACES
    assert item.summary.startswith("微博热榜 第1名，另在6个平台")


def test_the_hottest_are_listed_by_heat_and_ties_keep_their_order() -> None:
    material = dossier(
        [
            candidate("第一件", heat=40),
            candidate("第二件", heat=90),
            candidate("第三件", heat=90),
            candidate("第四件", heat=10),
        ]
    )
    # 入选的先后是 S1 到 S4；按热度排，90 的两件并列，保持入选时谁先谁后
    assert document(material).hottest == ("S2", "S3", "S1", "S4")


def test_only_so_many_are_listed_as_the_hottest() -> None:
    doc = document(sample_dossier(HOT_LIMIT + 5))

    assert len(doc.hottest) == HOT_LIMIT
    heats = {item.ref: item.heat for item in doc.materials}
    listed = [heats[ref] for ref in doc.hottest]
    assert listed == sorted(listed, reverse=True)
    assert min(listed) >= max(heat for ref, heat in heats.items() if ref not in doc.hottest)


def test_only_web_addresses_become_links() -> None:
    story = candidate("带着奇怪地址的事", "weibo", "zhihu")
    first, second = story.appearances
    odd = replace(
        story,
        appearances=(replace(first, url="javascript:alert(1)"), replace(second, url="/relative")),
    )
    [item] = document(dossier([odd])).materials

    assert item.url == ""
    assert [place.url for place in item.places] == ["", ""]


def test_a_daily_rhythm_has_twenty_four_bars_and_marks_the_hours_to_come() -> None:
    # 六件事在 0 到 5 点各出现一件；报告在 16:00 生成，16 点以后的柱子还没到
    doc = document(sample_dossier(6))
    bars = doc.stats.bars

    assert len(bars) == 24
    assert [bar.label for bar in bars] == [str(hour) for hour in range(24)]
    assert [bar.future for bar in bars] == [False] * 16 + [True] * 8
    assert sum(bar.value for bar in bars) + doc.stats.carried == doc.stats.stories
    assert doc.stats.bar_unit == "小时"
    assert doc.stats.peak_value == max(bar.value for bar in bars)
    assert doc.stats.peak.endswith(":00")
    assert "–" in doc.stats.peak


def test_a_closed_period_has_no_future_bars() -> None:
    material = replace(sample_dossier(6), final=True, cutoff=DAY.end)
    assert not any(bar.future for bar in document(material).stats.bars)


def test_the_document_is_plain_json() -> None:
    data = document(notes=("提醒",)).to_json()

    restored = json.loads(json.dumps(data, ensure_ascii=False))
    assert restored["sections"][0]["paragraphs"][0][-1] == {"text": "", "ref": "S2", "number": "2"}
    assert restored["materials"][0]["places"][0]["source"] == "微博"
    assert restored["stats"]["bars"][0] == {"label": "0", "value": 0, "future": False}
    assert restored["hottest"][0] == "S1"


def test_prose_is_tidied_everywhere() -> None:
    draft = Draft(
        headline="GPT 6 同时登上 3 个平台",
        lead="这一天共出现 1308 件事[S1]",
        highlights=("排到第 1 名[S1]",),
        sections=(Section(title="第 1 栏", kicker="涨了 3% 以上", paragraphs=("有 2 件事[S1]",)),),
        watch=("还有 1 件事[S1]",),
    )
    doc = document(draft=draft)

    assert doc.headline == "GPT 6同时登上3个平台"
    assert doc.lead[0].text == "这一天共出现1308件事"
    assert doc.highlights[0][0].text == "排到第1名"
    assert (doc.sections[0].title, doc.sections[0].kicker) == ("第1栏", "涨了3%以上")
    assert doc.sections[0].paragraphs[0][0].text == "有2件事"
    assert doc.watch[0][0].text == "还有1件事"
