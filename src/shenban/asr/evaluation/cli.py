import argparse
from pathlib import Path
from typing import Literal

from shenban.asr.evaluation.comparison import compare
from shenban.asr.evaluation.config import load_comparison_plan
from shenban.asr.evaluation.render import render_report


class Arguments(argparse.Namespace):
    config: Path
    plot: bool
    font: Path | None


def main() -> None:
    parser = argparse.ArgumentParser(description="按固定配对规则汇总完整验证和测试结果")
    parser.add_argument("--config", type=Path, default=Path("configs/paired-comparison.json"))
    parser.add_argument("--plot", action="store_true")
    parser.add_argument("--font", type=Path)
    args = parser.parse_args(namespace=Arguments())
    plan = load_comparison_plan(args.config)
    splits: tuple[Literal["dev", "test"], ...] = ("dev", "test")
    reports = []
    for split in splits:
        report = compare(plan, split)
        reports.append(report)
        bounds = report.paired_interval
        print(
            f"{split}：{report.samples} 条，CER {report.before.cer * 100:.2f}% → {report.after.cer * 100:.2f}%，"
            f"变化 {bounds.estimate * 100:.2f} 个百分点，"
            f"{bounds.confidence_level * 100:.0f}% 区间 [{bounds.lower * 100:.2f}, {bounds.upper * 100:.2f}]"
        )
        print(f"记录：{plan.output_root / split / 'comparison.json'}")
    (plan.output_root / "report.md").write_text(render_report(reports[0], reports[1]))
    if args.plot:
        from shenban.asr.evaluation.plot import plot_report

        print(f"对照图：{plot_report(reports[0], reports[1], args.font)}")


if __name__ == "__main__":
    main()
