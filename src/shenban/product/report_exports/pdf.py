from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from pathlib import Path
from string import Formatter
from threading import Lock
from typing import TYPE_CHECKING

from shenban.product.reports.models import ReportMetric, ReportVersion

if TYPE_CHECKING:
    from matplotlib.backends.backend_pdf import PdfPages
    from matplotlib.figure import Figure
    from matplotlib.font_manager import FontProperties
    from matplotlib.ft2font import FT2Font

_TITLE = "康复辅助记录"
_LAYOUT = "rehabilitation-support-v1"
_PAGE_NUMBER = "第 {number} 页 / 共 {total} 页"
_SECTIONS = ("报告版本", "评估与计分", "复核与签发", "专业结论")
_REPORT_DETAILS = """第 {report.version} 版  修订 {report.revision}  已签发
报告编号  {report.report_id}
报告版本编号  {report.report_version_id}
评估编号  {report.assessment_id}
评估周期  {report.period.start} 至 {report.period.end}  {report.period.tz}
生成时间  {generated_at}"""
_SCORE_SOURCE = """量表  {source.scale_title}
量表第 {source.version} 版  计分方式  {method}
量表编号  {source.scale_id}
量表版本编号  {source.scale_version_id}
量表审核编号  {source.review_ref}
评估完成时间  {source.completed_at}"""
_SCORE_EVIDENCE = """有效评分  {score.sample_count} 项  分子 {score.numerator}  分母 {score.denominator}
计算版本{version_separator}{score.calculation_version}
计分周期  {score.period.start} 至 {score.period.end}  {score.period.timezone}
分数更新时间  {score.updated_at}"""
_SCORE_DETAILS = "评估分数  {score.value} 分\n" + _SCORE_EVIDENCE
_CAPABILITY_DETAILS = "{label}  {score.value} 分  计分方式  {method}\n" + _SCORE_EVIDENCE
_REVIEW_DETAILS = """作者编号  {report.author_id}
复核人编号  {report.reviewed_by}
复核时间  {report.reviewed_at}
签发人编号  {report.signed_by}
签发时间  {report.signed_at}
内容快照哈希
{report.snapshot_hash}"""
_SCORE_METHODS = {"mean": "算术平均", "sum": "求和"}
_CAPABILITY_LABELS = {
    "pronunciationClarity": "发音清晰度",
    "wordExpression": "词语表达",
    "sentenceExpression": "句子表达",
}
_TEMPLATE_PATTERNS = (
    _TITLE,
    _PAGE_NUMBER,
    *_SECTIONS,
    _REPORT_DETAILS,
    _SCORE_SOURCE,
    _SCORE_DETAILS,
    _REVIEW_DETAILS,
)
_TEMPLATE_TEXT = (
    "".join(literal for literal, _, _, _ in Formatter().parse("".join(_TEMPLATE_PATTERNS)))
    + "".join(_SCORE_METHODS.values())
    + "0123456789abcdef.+-:"
)

_PAGE_WIDTH = 210 * 72 / 25.4
_PAGE_HEIGHT = 297 * 72 / 25.4
_MARGIN = 44
_BODY_TOP = _PAGE_HEIGHT - 88
_BODY_SIZE = 11
_IDENTIFIER_SIZE = 9
_LINE_HEIGHT = 17
_LINES_PER_PAGE = int((_BODY_TOP - 64) // _LINE_HEIGHT)
_ASCII_WORD_END = re.compile(r"[!-~]+$")
_FONT_RUN = re.compile(r"[ -~]+|[^ -~]+")
_CLOSING_PUNCTUATION = "，。！？、；：）》】」』〉〕］｝”’"
_OPENING_PUNCTUATION = "（《【「『〈〔［｛“‘"
_RENDER_LOCK = Lock()


@dataclass(frozen=True)
class _Font:
    face: FT2Font
    properties: FontProperties


@dataclass(frozen=True)
class _Fonts:
    chinese: _Font
    ascii: _Font

    def for_text(self, text: str) -> _Font:
        return self.ascii if text.isascii() else self.chinese

    def require_glyphs(self, text: str) -> None:
        for char in sorted(set(text) - {"\n", "\t"}):
            if not self.for_text(char).face.get_char_index(ord(char)):
                raise ValueError(f"PDF 字体缺少所需字形 U+{ord(char):04X}")

    def runs(self, text: str, size: float) -> Iterator[tuple[str, FontProperties, float]]:
        from matplotlib.ft2font import LoadFlags

        self.chinese.face.set_size(size, 72)
        self.ascii.face.set_size(size, 72)
        for match in _FONT_RUN.finditer(text):
            content = match.group()
            font = self.for_text(content)
            font.face.set_text(content, flags=LoadFlags.NO_HINTING)
            yield content, font.properties, font.face.get_width_height()[0] / 64


def _signed_conclusion(report: ReportVersion) -> str:
    conclusion = report.conclusion
    if (
        report.status != "signed"
        or report.signed_by is None
        or report.signed_at is None
        or report.notification_event_id is None
        or report.snapshot_hash is None
        or re.fullmatch(r"[0-9a-f]{64}", report.snapshot_hash) is None
        or report.reviewed_by is None
        or report.reviewed_at is None
        or report.author_id is None
        or report.submitted_by is None
        or not report.scores
        or conclusion is None
        or not conclusion.strip()
    ):
        raise ValueError("仅可导出复核及签发凭据完整的已签发报告")
    return conclusion


def _pdf_pages() -> type[PdfPages]:
    try:
        from matplotlib.backends.backend_pdf import PdfPages
    except (ImportError, OSError, RuntimeError) as error:
        raise RuntimeError("Matplotlib 的 PDF 后端不可用") from error
    return PdfPages


def _load_font(font_path: Path) -> _Font:
    from matplotlib.font_manager import FontProperties
    from matplotlib.ft2font import FT2Font

    if not font_path.is_file():
        raise ValueError("PDF 字体须为可读的普通文件")
    try:
        with font_path.open("rb") as source:
            if source.read(4) not in (b"\x00\x01\x00\x00", b"true"):
                raise ValueError("PDF 字体须为单字体的 TrueType 文件")
        font = FT2Font(font_path)
    except (OSError, RuntimeError) as error:
        raise ValueError("无法读取 PDF 字体") from error

    embedding = font.get_sfnt_table("OS/2")
    if not font.scalable or (embedding is not None and embedding["fsType"] & 0x0302):
        raise ValueError("PDF 字体须允许嵌入字体子集和轮廓")
    return _Font(font, FontProperties(fname=font_path))


def _load_fonts(font_path: Path) -> _Fonts:
    from matplotlib import get_data_path

    ascii_path = Path(get_data_path()) / "fonts" / "ttf" / "DejaVuSans.ttf"
    return _Fonts(_load_font(font_path), _load_font(ascii_path))


def pdf_available(font_path: Path) -> bool:
    try:
        if not font_path.is_file():
            return False
        _pdf_pages()
        _load_fonts(font_path).require_glyphs(_TEMPLATE_TEXT)
    except (ImportError, OSError, RuntimeError, ValueError):
        return False
    return True


def _wrap(paragraph: str, fonts: _Fonts, size: float) -> Iterator[str]:
    if not paragraph:
        yield ""
        return

    def fits(text: str) -> bool:
        return sum(width for _, _, width in fonts.runs(text, size)) <= _PAGE_WIDTH - 2 * _MARGIN

    while paragraph:
        low, high = 0, min(len(paragraph), 64)
        while fits(paragraph[:high]):
            if high == len(paragraph):
                yield paragraph
                return
            low, high = high, min(len(paragraph), high * 2)
        while high - low > 1:
            middle = (low + high) // 2
            if fits(paragraph[:middle]):
                low = middle
            else:
                high = middle

        if not low:
            raise ValueError("PDF 字形无法放入页面")
        while low > 1 and (paragraph[low] in _CLOSING_PUNCTUATION or paragraph[low - 1] in _OPENING_PUNCTUATION):
            low -= 1
        if "!" <= paragraph[low] <= "~":
            word = _ASCII_WORD_END.search(paragraph, 0, low)
            if word is not None and word.start():
                low = word.start()
        yield paragraph[:low].rstrip(" ")
        paragraph = paragraph[low:].lstrip(" ")


def _paginate(
    sections: tuple[str, ...], fonts: _Fonts, capability_versions: frozenset[str]
) -> list[list[tuple[str, bool, float]]]:
    pages: list[list[tuple[str, bool, float]]] = [[]]
    for heading, section in zip(_SECTIONS, sections, strict=True):
        if len(pages[-1]) > _LINES_PER_PAGE - 3:
            pages.append([])
        if pages[-1]:
            pages[-1].append(("", False, _BODY_SIZE))
        pages[-1].append((heading, True, _BODY_SIZE))
        for paragraph in section.expandtabs(4).split("\n"):
            size = _IDENTIFIER_SIZE if paragraph in capability_versions else _BODY_SIZE
            for line in _wrap(paragraph, fonts, size):
                if len(pages[-1]) == _LINES_PER_PAGE:
                    pages.append([])
                pages[-1].append((line, False, size))
    return pages


def _draw_line(
    figure: Figure,
    fonts: _Fonts,
    text: str,
    *,
    y: float,
    size: float,
    color: str = "black",
    centered: bool = False,
) -> None:
    runs = tuple(fonts.runs(text, size))
    x = (_PAGE_WIDTH - sum(width for _, _, width in runs)) / 2 if centered else _MARGIN
    for content, properties, width in runs:
        figure.text(
            x / _PAGE_WIDTH,
            y / _PAGE_HEIGHT,
            content,
            fontproperties=properties,
            fontsize=size,
            va="baseline",
            usetex=False,
            parse_math=False,
            color=color,
        )
        x += width


def _score_text(score: ReportMetric) -> str:
    method = score.method
    if method is None:
        return _SCORE_DETAILS.format(score=score, version_separator="  ")
    return _CAPABILITY_DETAILS.format(
        score=score, label=_CAPABILITY_LABELS[score.key], method=_SCORE_METHODS[method], version_separator="\n"
    )


def render_pdf(report: ReportVersion, *, font_path: Path, generated_at: datetime) -> bytes:
    conclusion = _signed_conclusion(report)
    pdf_pages = _pdf_pages()
    from matplotlib import rc_context
    from matplotlib.figure import Figure

    fonts = _load_fonts(font_path)
    score_source = _SCORE_SOURCE.format(source=report.score_source, method=_SCORE_METHODS[report.score_source.method])
    sections = (
        _REPORT_DETAILS.format(report=report, generated_at=generated_at),
        "\n".join((score_source, *(_score_text(score) for score in report.scores))),
        _REVIEW_DETAILS.format(report=report),
        conclusion,
    )
    fonts.require_glyphs(_TEMPLATE_TEXT + "".join(sections))
    capability_versions = frozenset(score.calculation_version for score in report.scores if score.method is not None)
    pages = _paginate(sections, fonts, capability_versions)
    buffer = BytesIO()
    with (
        _RENDER_LOCK,
        rc_context({"pdf.fonttype": 42, "pdf.use14corefonts": False, "savefig.bbox": None}),
        pdf_pages(buffer, metadata={"Title": _TITLE, "Subject": _LAYOUT, "CreationDate": generated_at}) as document,
    ):
        figure = Figure(figsize=(_PAGE_WIDTH / 72, _PAGE_HEIGHT / 72), facecolor="white")
        figure.set_layout_engine("none")
        for number, page in enumerate(pages, 1):
            _draw_line(figure, fonts, _TITLE, y=_PAGE_HEIGHT - _MARGIN - 12, size=20)
            for index, (line, heading, size) in enumerate(page):
                if line:
                    _draw_line(
                        figure,
                        fonts,
                        line,
                        y=_BODY_TOP - index * _LINE_HEIGHT,
                        size=size,
                        color="#21445c" if heading else "black",
                    )
            _draw_line(figure, fonts, _PAGE_NUMBER.format(number=number, total=len(pages)), y=36, size=9, centered=True)
            document.savefig(figure, facecolor="white", transparent=False)
            figure.clear()
    return buffer.getvalue()
