import re
import shutil
import subprocess
import sys
import unittest
from datetime import UTC, date, datetime
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

from shenban.product.overview.models import MetricPeriod
from shenban.product.report_exports.pdf import pdf_available, render_pdf
from shenban.product.reports.models import ReportMetric, ReportPeriod, ReportScoreSource, ReportVersion
from shenban.product.reports.repository import content_hash

FONT_PATH = Path("/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf")
COMPLETED_AT = datetime(2026, 11, 29, 2, 0, tzinfo=UTC)
REVIEWED_AT = datetime(2026, 11, 30, 3, 15, tzinfo=UTC)
SIGNED_AT = datetime(2026, 12, 1, 4, 30, tzinfo=UTC)
GENERATED_AT = datetime(2026, 12, 3, 5, 45, tzinfo=UTC)


def signed_report(conclusion: str) -> ReportVersion:
    day = date(2026, 11, 29)
    report = ReportVersion(
        report_id=UUID(int=1),
        report_version_id=UUID(int=2),
        child_id=UUID(int=3),
        org_id=UUID(int=4),
        assessment_id=UUID(int=5),
        period=ReportPeriod(start=day, end=day, tz="Asia/Shanghai"),
        version=2,
        revision=7,
        status="signed",
        updated_at=SIGNED_AT,
        scores=(
            ReportMetric(
                value=1.5,
                sample_count=2,
                period=MetricPeriod(start=day, end=day, timezone="Asia/Shanghai"),
                calculation_version="assessment-score/v1/test/mean",
                updated_at=COMPLETED_AT,
                numerator=3,
                denominator=2,
            ),
        ),
        score_source=ReportScoreSource(
            scale_id=UUID(int=6),
            scale_version_id=UUID(int=7),
            scale_title="虚构表达量表",
            version=3,
            review_ref=UUID(int=8),
            completed_at=COMPLETED_AT,
            method="mean",
            numerator=3,
            denominator=2,
            sample_count=2,
        ),
        conclusion=conclusion,
        author_id=UUID(int=9),
        submitted_by=UUID(int=9),
        reviewed_by=UUID(int=10),
        reviewed_at=REVIEWED_AT,
        signed_by=UUID(int=11),
        signed_at=SIGNED_AT,
        notification_event_id=UUID(int=12),
    )
    return report.model_copy(update={"snapshot_hash": content_hash(report)})


def pdf_text(payload: bytes) -> str:
    return subprocess.run(
        ["pdftotext", "-enc", "UTF-8", "-layout", "-", "-"], input=payload, capture_output=True, check=True
    ).stdout.decode("utf-8")


class PdfInputTests(unittest.TestCase):
    def test_rejects_draft_or_incomplete_signing_evidence(self) -> None:
        report = signed_report("虚构观察。")
        for change in (
            {"status": "draft"},
            {"signed_by": None},
            {"signed_at": None},
            {"reviewed_by": None},
            {"reviewed_at": None},
            {"snapshot_hash": None},
            {"snapshot_hash": "invalid"},
            {"notification_event_id": None},
        ):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "已签发"):
                render_pdf(report.model_copy(update=change), font_path=FONT_PATH, generated_at=GENERATED_AT)

    @unittest.skipUnless(FONT_PATH.is_file(), "需要本地中文字体路径")
    def test_reports_missing_optional_backend(self) -> None:
        with patch.dict(sys.modules, {"matplotlib": None, "matplotlib.backends.backend_pdf": None}):
            self.assertFalse(pdf_available(FONT_PATH))
            with self.assertRaisesRegex(RuntimeError, "Matplotlib"):
                render_pdf(signed_report("虚构观察。"), font_path=FONT_PATH, generated_at=GENERATED_AT)


@unittest.skipUnless(find_spec("matplotlib") and FONT_PATH.is_file(), "需要本地 Matplotlib 和中文字体")
class PdfRenderingTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("pdftotext"), "需要本地 pdftotext")
    def test_exports_searchable_signed_version(self) -> None:
        report = signed_report("虚构观察：本次完成两项记录。原文保留 $x$。")
        self.assertTrue(pdf_available(FONT_PATH))
        payload = render_pdf(report, font_path=FONT_PATH, generated_at=GENERATED_AT)
        self.assertTrue(payload.startswith(b"%PDF-"))
        text = " ".join(pdf_text(payload).split())
        for expected in (
            "第 2 版",
            "修订 7",
            "已签发",
            "2026-11-29",
            "Asia/Shanghai",
            "虚构表达量表",
            "1.5 分",
            "算术平均",
            "assessment-score/v1/test/mean",
            "2026-11-30 03:15:00+00:00",
            "2026-12-01 04:30:00+00:00",
            "2026-12-03 05:45:00+00:00",
            "虚构观察：本次完成两项记录。原文保留 $x$。",
            str(report.snapshot_hash),
            "00000000-0000-0000-0000-000000000002",
            "00000000-0000-0000-0000-000000000008",
            "复核人编号 00000000-0000-0000-0000-00000000000a",
            "签发人编号 00000000-0000-0000-0000-00000000000b",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, text)

    @unittest.skipUnless(shutil.which("pdftotext"), "需要本地 pdftotext")
    def test_pdf_marks_the_saved_capability_and_its_own_scoring_method(self) -> None:
        report = signed_report("隔离测试中的专业观察。")
        overall = report.scores[0]
        scale_version = report.score_source.scale_version_id
        word = ReportMetric(
            key="wordExpression",
            value=3,
            sample_count=2,
            period=overall.period,
            calculation_version=f"assessment-capability-score/v1/{scale_version}/wordExpression/sum",
            updated_at=overall.updated_at,
            numerator=3,
            denominator=1,
            method="sum",
        )
        report = report.model_copy(update={"scores": (overall, word)})
        report = report.model_copy(update={"snapshot_hash": content_hash(report)})
        payload = render_pdf(report, font_path=FONT_PATH, generated_at=GENERATED_AT)
        text = " ".join(pdf_text(payload).split())
        self.assertIn("词语表达 3 分 计分方式 求和", text)
        self.assertIn("有效评分 2 项 分子 3 分母 1", text)
        self.assertIn(word.calculation_version, text)

    @unittest.skipUnless(shutil.which("pdftotext"), "需要本地 pdftotext")
    def test_preserves_order_and_text_across_pages(self) -> None:
        paragraph = "段首" + "虚构评估过程连续记录，保留每个汉字。" * 12 + "段末。"
        notes = [f"记录 {index:03d} 虚构观察" for index in range(110)]
        conclusion = "\n".join((paragraph, *notes, "末尾核对完成。"))
        pdf = render_pdf(signed_report(conclusion), font_path=FONT_PATH, generated_at=GENERATED_AT)
        pages = [page for page in pdf_text(pdf).split("\f") if page.strip()]
        self.assertGreaterEqual(len(pages), 3)
        body = []
        for number, page in enumerate(pages, 1):
            flat = "".join(page.split())
            footer = f"第{number}页/共{len(pages)}页"
            with self.subTest(page=number):
                self.assertTrue(flat.startswith("康复辅助记录"))
                self.assertTrue(flat.endswith(footer))
                self.assertFalse(any(line.lstrip().startswith(("，", "。")) for line in page.splitlines()))
            body.append(flat.removeprefix("康复辅助记录").removesuffix(footer))
        text = "".join(body)
        self.assertIn(paragraph, text)
        self.assertEqual(re.findall(r"记录(\d{3})虚构观察", text), [f"{index:03d}" for index in range(110)])
        self.assertTrue(text.endswith("末尾核对完成。"))

    def test_rejects_missing_invalid_and_incomplete_fonts(self) -> None:
        from matplotlib import get_data_path

        ascii_font = Path(get_data_path()) / "fonts" / "ttf" / "DejaVuSans.ttf"
        for font_path in (FONT_PATH.with_name("missing-report-test-font.ttf"), Path(__file__), ascii_font):
            with self.subTest(font=font_path):
                self.assertFalse(pdf_available(font_path))
                with self.assertRaises(ValueError):
                    render_pdf(signed_report("虚构观察。"), font_path=font_path, generated_at=GENERATED_AT)

        with self.assertRaisesRegex(ValueError, "缺少所需字形"):
            render_pdf(signed_report("虚构观察含缺字𠮷。"), font_path=FONT_PATH, generated_at=GENERATED_AT)
