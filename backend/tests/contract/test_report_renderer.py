"""契约测试：排版器（editorial/adapters/report）。

用真的 Typst 引擎把文档排成 PDF，再用 pypdf 把它读回来核对：是不是合法的 PDF、
文字在不在、编号和标题的链接指向哪里。不需要数据库和网络。

版面好不好看这里测不了，那要靠人看；这里守的是「排得出来、内容不丢、链接是对的」。
"""

import io
from dataclasses import replace
from datetime import UTC, timedelta
from pathlib import Path

import pytest
from pypdf import PdfReader

from buzzhive.editorial.adapters.report import typst_renderer
from buzzhive.editorial.adapters.report.typst_renderer import TypstReportRenderer
from buzzhive.editorial.domain.draft import Draft, Section
from buzzhive.editorial.domain.edition import Usage, Writer
from buzzhive.editorial.domain.errors import TypesettingError
from buzzhive.editorial.domain.material import Dossier
from buzzhive.editorial.domain.report import LAYOUT, ReportDocument, build_report
from buzzhive.editorial.domain.scope import Scope
from buzzhive.editorial.domain.template import compose_template
from tests.editorial_support import (
    NOW,
    TZ,
    WEEK,
    candidate,
    dossier,
    draft_of,
    draft_payload,
    sample_dossier,
)

PNG = b"\x89PNG\r\n\x1a\n"


@pytest.fixture(scope="module")
def renderer() -> TypstReportRenderer:
    return TypstReportRenderer()


def document(
    material: Dossier | None = None,
    *,
    draft: Draft | None = None,
    writer: Writer = Writer.MODEL,
    notes: tuple[str, ...] = (),
) -> ReportDocument:
    material = material or sample_dossier(8)
    by_model = writer is Writer.MODEL
    return build_report(
        scope_label=material.scope_label,
        project_guide=material.scope.is_project_guide,
        period=material.period,
        revision=2,
        final=material.final,
        cutoff=material.cutoff,
        published_at=NOW + timedelta(minutes=1),
        draft=draft or draft_of(draft_payload()),
        materials=material.materials,
        stats=material.stats,
        writer=writer,
        model="some-model" if by_model else None,
        usage=Usage(calls=1, prompt_tokens=9000, completion_tokens=2000, duration_ms=40_000)
        if by_model
        else Usage(),
        notes=notes,
        tz=TZ,
    )


def read(pdf: bytes) -> PdfReader:
    return PdfReader(io.BytesIO(pdf))


def text_of(pdf: bytes) -> str:
    """PDF 里的全部文字，去掉空白（排版会在任何地方折行）。"""
    return "".join("".join(page.extract_text().split()) for page in read(pdf).pages)


def links_of(pdf: bytes) -> tuple[list[str], int]:
    """外链的地址，以及文档内部跳转的个数。"""
    external: list[str] = []
    internal = 0
    for page in read(pdf).pages:
        for annotation in page.get("/Annots") or ():
            note = annotation.get_object()
            if note.get("/Subtype") != "/Link":
                continue
            action = note.get("/A")
            if action is not None and "/URI" in action:
                external.append(str(action["/URI"]))
            else:
                internal += 1
    return external, internal


def bookmarks_of(pdf: bytes) -> list[str]:
    """PDF 书签里的标题，去掉空白。版面的书签只有一层。"""
    return [
        "".join(str(item.title).split()) for item in read(pdf).outline if not isinstance(item, list)
    ]


# ---------------------------------------------------------------- 排得出来


def test_a_report_is_a_valid_pdf_with_a_cover(renderer: TypstReportRenderer) -> None:
    report = renderer.render(document())

    assert report.pdf.startswith(b"%PDF-")
    assert report.pdf.rstrip().endswith(b"%%EOF")
    assert report.cover.startswith(PNG)
    assert report.layout == LAYOUT
    pages = read(report.pdf).pages
    assert report.pages == len(pages) >= 1
    # A4 竖排
    width, height = (round(float(side)) for side in pages[0].mediabox[2:])
    assert (width, height) == (595, 842)
    assert report.info.size == len(report.pdf)
    assert (report.info.pages, report.info.layout) == (report.pages, LAYOUT)


def test_the_same_document_always_yields_the_same_bytes(renderer: TypstReportRenderer) -> None:
    """排版是确定的：同一份文档排两次，字节相同。排版失败因此不值得重试。"""
    doc = document()
    first, second = renderer.render(doc), TypstReportRenderer().render(doc)

    assert first.pdf == second.pdf
    assert first.cover == second.cover
    # 文件信息里的创建时间是发表的那一刻，不是排版的那一刻
    metadata = read(first.pdf).metadata
    assert metadata is not None
    created = metadata.creation_date
    assert created is not None
    assert created.astimezone(UTC) == NOW + timedelta(minutes=1)


def test_the_fonts_this_machine_needs_are_present(renderer: TypstReportRenderer) -> None:
    """跑测试的机器上要有中文字体，否则下面核对文字的测试没有意义。"""
    assert not renderer.missing_fonts()


# ---------------------------------------------------------------- 内容不丢


def test_the_pdf_contains_the_whole_edition(renderer: TypstReportRenderer) -> None:
    material = sample_dossier(8)
    report = renderer.render(document(material, notes=("第二栏有一个数字在素材里找不到",)))
    text = text_of(report.pdf)

    # 刊头
    for piece in ("BuzzHive", "全网日报", "12-11", "2026年12月11日星期五", "第2版", "未定稿"):
        assert piece in text, piece
    # 正文
    payload = draft_payload()
    assert payload["headline"] in text
    for section in payload["sections"]:
        assert section["title"] in text
        assert section["kicker"] in text
    assert "接下来留意" in text
    # 每一件素材的标题都在文末的清单里
    for item in material.materials:
        assert item.story.title in text, item.ref
    # 来历与校对提醒
    for piece in ("some-model撰写", "规则选稿", "模型撰写", "规则校对", "校对提醒"):
        assert piece in text, piece
    assert "第二栏有一个数字在素材里找不到" in text
    assert "调用模型1次" in text
    # 素材编号在版面上是数字，不是 [S1] 这样的原文
    assert "[S1]" not in text


def test_citations_jump_to_the_material_and_titles_open_the_original(
    renderer: TypstReportRenderer,
) -> None:
    material = sample_dossier(8)
    doc = document(material)
    external, internal = links_of(renderer.render(doc).pdf)

    # 每件素材的原文地址都能点开
    for item in material.materials:
        assert item.story.appearances[0].url in external, item.ref
    # 跳到文末索引的链接有三处：正文里每出现一次编号有一个；「热度前十」的每一行有一个；
    # 第二篇起，侧栏里列出的每件素材有一个
    in_text = (
        sum(1 for run in doc.lead if run.ref)
        + sum(1 for line in (*doc.highlights, *doc.watch) for run in line if run.ref)
        + sum(1 for s in doc.sections for paragraph in s.paragraphs for run in paragraph if run.ref)
    )
    later = doc.sections[1:]  # 第一篇旁边的侧栏是导读，不列素材
    # 侧栏的素材不超过旁边正文的高度，放不下的不列：所以每篇至少一件，至多是它用到的全部
    least = in_text + len(doc.hottest) + sum(1 for section in later if section.refs)
    most = in_text + len(doc.hottest) + sum(len(section.refs) for section in later)
    assert least <= internal <= most


def test_every_article_is_a_bookmark(renderer: TypstReportRenderer) -> None:
    """每篇的标题进 PDF 的书签：在阅读器的目录里点一下就到那一篇。"""
    doc = document()

    assert bookmarks_of(renderer.render(doc).pdf) == [section.title for section in doc.sections]


def test_a_template_edition_says_so_up_front(renderer: TypstReportRenderer) -> None:
    report = renderer.render(document(writer=Writer.TEMPLATE, notes=("模型调用失败：HTTP 503",)))
    text = text_of(report.pdf)

    assert "这是按规则生成的简版" in text
    assert "没有用上模型的原因：模型调用失败：HTTP503" in text
    assert "规则模板生成" in text
    assert "模板撰写" in text
    assert "调用模型" not in text
    assert "校对提醒" not in text


def test_a_weekly_report(renderer: TypstReportRenderer) -> None:
    text = text_of(renderer.render(document(sample_dossier(6, period=WEEK))).pdf)

    for piece in ("全网周报", "第50周", "2026-W50", "12月7日—12月13日", "各天新出现的事件数"):
        assert piece in text, piece


# ---------------------------------------------------------------- 外来的文字不会弄坏版面

HOSTILE = [
    '#import "x": *  #pagebreak()',  # 排版引擎的指令
    "$x^2$ *粗体* _斜体_ `代码` <label> @引用 \\换行",  # 它的标记
    "]) #panic() // 提前收尾",
    "{{ }} [[ ]] (( )) \" ' \\ / \\\\",
    "😀 表情和 𝒳 少见的字符",
    "超长的标题" * 60,
    "https://example.com/a?b=c&d=e#f",
]


@pytest.mark.parametrize("title", HOSTILE)
def test_hostile_text_is_typeset_as_plain_text(renderer: TypstReportRenderer, title: str) -> None:
    """标题来自外面的网站，正文来自模型：里面有什么都只当文字排，不当指令执行。"""
    material = dossier([candidate(title, "weibo", "zhihu"), candidate("另一件事", "github")])
    draft = Draft(
        headline=title[:60],
        lead=f"{title[:80]}[S1]",
        highlights=(f"{title[:60]}[S1]", "另一件事也在榜上[S2]"),
        sections=(Section(title=title[:30], kicker=title[:40], paragraphs=(f"{title}[S1][S2]",)),),
        watch=(),
    )

    report = renderer.render(document(material, draft=draft))

    assert report.pdf.startswith(b"%PDF-")
    assert "另一件事" in text_of(report.pdf)


def test_the_sparsest_edition_still_typesets(renderer: TypstReportRenderer) -> None:
    """一件素材、一栏、没有点题、没有「接下来留意」、没有校对提醒。"""
    material = dossier([candidate("唯一的一件事", "wallstreetcn")])
    draft = Draft(
        headline="只有一件事",
        lead="这段时间只有一件事[S1]",
        highlights=(),
        sections=(Section(title="仅此一栏", kicker="", paragraphs=("就是它[S1]",)),),
        watch=(),
    )

    report = renderer.render(document(material, draft=draft))

    text = text_of(report.pdf)
    assert "仅此一栏" in text
    assert "接下来留意" not in text
    assert report.pages == 1


def test_github_guide_links_each_description_directly_to_its_repo(
    renderer: TypstReportRenderer,
) -> None:
    material = dossier(
        [
            candidate(f"team/tool-{i}", "github", excerpt=f"绘制地图的工具{i}", rank=i)
            for i in range(1, 11)
        ],
        scope=Scope.parse("source:github"),
        scope_label="GitHub",
        period=WEEK,
    )
    draft = compose_template(material)
    report = renderer.render(document(material, draft=draft, writer=Writer.TEMPLATE))
    text = text_of(report.pdf)
    assert "周榜精选：10个热门项目" in text
    assert "规则简版" in text
    assert "入选素材热度" not in text
    assert "三个平台" not in text
    assert bookmarks_of(report.pdf) == [s.title for s in draft.sections]
    assert set(links_of(report.pdf)[0]) == {m.story.lead.url for m in material.materials}
    for i in range(1, 11):
        assert f"绘制地图的工具{i}" in text
        assert f"周榜最高第{i}名" in text


def test_a_long_edition_runs_over_several_pages(renderer: TypstReportRenderer) -> None:
    material = sample_dossier(60)
    report = renderer.render(document(material))

    assert report.pages >= 3
    assert material.materials[-1].story.title in text_of(report.pdf)  # 最后一件也在


def test_project_feature_index_and_inner_pages(renderer: TypstReportRenderer) -> None:
    material = dossier(
        [candidate(f"maps/cities-{i}", "github", rank=i) for i in range(1, 11)],
        scope=Scope.parse("source:github"),
        scope_label="GitHub",
    )
    first, *rest = material.materials
    story = replace(
        first.story, appearances=(replace(first.story.lead, heat=1234, language="Rust"),)
    )
    material = replace(material, materials=(replace(first, story=story, readme="Maps"), *rest))
    draft = Draft(
        headline="城市表格怎么变成地图？",
        lead="这两个项目从不同的数据源出发。[S1][S2]",
        highlights=("想给文章配图，先看地图导出格式。[S1]",),
        sections=tuple(
            Section(
                title=m.story.title,
                kicker=f"把城市数据绘制成地图{m.ref[1:]}",
                paragraphs=(
                    f"把地理坐标和读数一起写在表格里，工具会把每行数据对应的位置标到地图上[{m.ref}]。",
                    f"场景：比如把本月各城降雨量画在一起，比较各地降雨情况[{m.ref}]。",
                    f"留意：导入之前要统一不同表格里的计量单位[{m.ref}]。",
                ),
            )
            for m in material.materials
        ),
        watch=(),
    )
    report = renderer.render(document(material, draft=draft))
    front, left, right = ["".join(p.extract_text().split()) for p in read(report.pdf).pages]
    assert "项目速览" in front
    assert "cities-10" in front
    assert "1,234" in front
    assert "maps/cities-1" in left
    assert "maps/cities-10" in right
    assert "计量单位" in right
    external, internal = links_of(report.pdf)
    assert internal >= 10
    assert first.story.lead.url + "#readme" in external


# ---------------------------------------------------------------- 一篇放不下时怎么拆

STEMS = "甲乙丙丁戊"


def marked(section: int, paragraph: int, length: int) -> str:
    """一段占位的正文：开头和结尾各有一个认得出来的记号。"""
    name = f"{STEMS[section]}栏{STEMS[paragraph]}段"
    return f"{name}起" + "这是一句用来占地方的话，" * length + f"{name}止[S1]"


def long_draft(sections: int, paragraphs: int, length: int) -> Draft:
    return Draft(
        headline="几篇很长的文章",
        lead="每一篇都比页面上剩下的地方长[S1]",
        highlights=("第一件事[S1]", "第二件事[S2]"),
        sections=tuple(
            Section(
                title=f"{STEMS[s]}栏",
                kicker="一篇放不下",
                paragraphs=tuple(marked(s, k, length) for k in range(paragraphs)),
            )
            for s in range(sections)
        ),
        watch=(),
    )


def test_an_article_that_does_not_fit_continues_overleaf_with_nothing_lost(
    renderer: TypstReportRenderer,
) -> None:
    """页底放不下的一篇在段落之间拆开，后半截到下一页，侧栏注明「接上页」。"""
    draft = long_draft(sections=3, paragraphs=5, length=14)
    report = renderer.render(document(draft=draft))
    text = text_of(report.pdf)

    assert report.pages >= 3
    assert "接上页" in text
    # 每一段都在，而且各出现一次：拆开不丢字，也不重复
    for s in range(3):
        for k in range(5):
            for end in ("起", "止"):
                assert text.count(f"{STEMS[s]}栏{STEMS[k]}段{end}") == 1, (s, k, end)
    # 拆开的那一篇只在开头有标题：书签仍是一篇一个
    assert bookmarks_of(report.pdf) == ["甲栏", "乙栏", "丙栏"]


def test_a_short_edition_is_not_split(renderer: TypstReportRenderer) -> None:
    assert "接上页" not in text_of(renderer.render(document()).pdf)


def test_a_paragraph_longer_than_a_page_still_runs_on(renderer: TypstReportRenderer) -> None:
    """一段就比一页长：没有段落之间的断处可用，交给排版引擎逐行去断，字不能丢。"""
    draft = long_draft(sections=2, paragraphs=1, length=170)
    report = renderer.render(document(draft=draft))
    text = text_of(report.pdf)

    assert report.pages >= 4
    for s in range(2):
        for end in ("起", "止"):
            assert text.count(f"{STEMS[s]}栏甲段{end}") == 1, (s, end)


# ---------------------------------------------------------------- 排不出来


def test_a_broken_layout_raises_a_typesetting_error(
    renderer: TypstReportRenderer, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    broken = tmp_path / "report.typ"
    broken.write_text("#let data = json(bytes(sys.inputs.report))\n#data.no_such_field\n")
    monkeypatch.setattr(typst_renderer, "TEMPLATE", broken)

    with pytest.raises(TypesettingError, match="排版失败"):
        renderer.render(document())


def test_extra_font_directories_are_searched(tmp_path: Path) -> None:
    """没装中文字体的机器靠这个参数把字体指给排版器；目录是空的也不该出错。"""
    renderer = TypstReportRenderer(font_paths=[tmp_path])

    assert renderer.render(replace(document(), revision=9)).pdf.startswith(b"%PDF-")
