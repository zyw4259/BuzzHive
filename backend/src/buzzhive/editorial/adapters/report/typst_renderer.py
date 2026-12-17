"""用 Typst 把报告排成 PDF。

Typst 是一个排版引擎，随 Python 包装好，不需要另装程序或浏览器。版面写在同目录的
report.typ 和 github.typ 里；数据整理成 JSON 经 sys.inputs 传给它。外来的文字当作字符串，
不当作标记解析，所以标题里出现任何符号都不会破坏版面，也没有注入的问题。
"""

import json
import logging
from collections.abc import Sequence
from pathlib import Path

import typst

from buzzhive.editorial.domain.edition import Report
from buzzhive.editorial.domain.errors import TypesettingError
from buzzhive.editorial.domain.report import LAYOUT, ReportDocument

log = logging.getLogger(__name__)

TEMPLATE = Path(__file__).with_name("report.typ")
PROJECT_TEMPLATE = TEMPLATE.with_name("github.typ")
COVER_PPI = 72  # 预览图的分辨率：A4 一页是 595 × 842 像素，当缩略图足够
# 版面按顺序取第一个装了的字体：正文用宋体，小字说明用黑体。宋体一个都没有时引擎会退到
# 黑体，版面走样但读得了；两类都没有的机器排不出中文
CJK_FONTS = (
    "Songti SC",
    "Source Han Serif SC",
    "Noto Serif CJK SC",
    "STSong",
    "SimSun",
    "PingFang SC",
    "Hiragino Sans GB",
    "Source Han Sans SC",
    "Noto Sans CJK SC",
    "Microsoft YaHei",
    "WenQuanYi Micro Hei",
)


class TypstReportRenderer:
    def __init__(self, *, font_paths: Sequence[Path] = ()) -> None:
        self._font_paths = [str(path) for path in font_paths]

    def render(self, document: ReportDocument) -> Report:
        inputs = {"report": json.dumps(document.to_json(), ensure_ascii=False)}
        try:
            # 每次新建一个编译器：它不保证能在线程之间共用，而建一个只要零点几秒
            template = PROJECT_TEMPLATE if document.project_guide else TEMPLATE
            compiler = typst.Compiler(str(template), font_paths=self._font_paths, sys_inputs=inputs)
            # 文件信息里的创建时间用发表时刻，不用「现在」：同一份文档排两次，字节相同
            pdf = compiler.compile(format="pdf", timestamp=document.stamp)
            pages = compiler.compile(format="png", ppi=COVER_PPI)
        except typst.TypstError as exc:
            raise TypesettingError(f"排版失败：{_first_line(exc)}") from exc
        if isinstance(pages, bytes):  # 只有一页时引擎直接返回这一页
            pages = [pages]
        if not isinstance(pdf, bytes) or not pages:
            raise TypesettingError("排版失败：排版引擎没有给出结果")
        return Report(pdf=pdf, cover=pages[0], pages=len(pages), layout=LAYOUT)

    def missing_fonts(self) -> bool:
        """这台机器上是否一个中文字体都找不到。启动时查一次，找不到就提醒。"""
        families = set(typst.Fonts(font_paths=self._font_paths).families())
        return not any(name in families for name in CJK_FONTS)


def _first_line(exc: Exception) -> str:
    text = str(exc).strip()
    return text.splitlines()[0][:300] if text else type(exc).__name__
