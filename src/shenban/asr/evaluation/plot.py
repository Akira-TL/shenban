from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.font_manager import FontProperties

from shenban.asr.evaluation.comparison import ComparisonReport


def plot_report(validation: ComparisonReport, test: ComparisonReport, font_path: Path | None = None) -> Path:
    candidates = (
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
        Path("/mnt/c/Windows/Fonts/msyh.ttc"),
    )
    font_file = font_path or next((path for path in candidates if path.is_file()), None)
    if font_file is None or not font_file.is_file():
        raise ValueError("需要可用中文字体；可通过 --font 指定现有字体文件")
    font = FontProperties(fname=str(font_file))
    matplotlib.rcParams["svg.fonttype"] = "path"
    figure = plt.figure(figsize=(12, 5.8))
    grid = figure.add_gridspec(1, 2, width_ratios=(1.5, 1))
    left = figure.add_subplot(grid[0, 0])
    right = figure.add_subplot(grid[0, 1])
    y = np.arange(len(test.speakers))
    before = [speaker.before_cer * 100 for speaker in test.speakers]
    after = [speaker.after_cer * 100 for speaker in test.speakers]
    left.barh(y - 0.18, before, height=0.34, color="#668cb8", label="原始模型")
    left.barh(y + 0.18, after, height=0.34, color="#d97a4d", label="领域适配")
    left.set_yticks(y, [speaker.paired.speaker_id for speaker in test.speakers])
    left.invert_yaxis()
    left.set_xlim(0, max(max(before), max(after), 1) * 1.23)
    left.set_xlabel("字符错误率 CER（%，越低越好）", fontproperties=font)
    left.set_title("六位测试说话者的点估计", fontproperties=font, pad=12)
    left.legend(prop=font, frameon=False)
    left.grid(axis="x", alpha=0.2)
    left.set_axisbelow(True)
    for index, (original, adapted) in enumerate(zip(before, after, strict=True)):
        left.text(original + 2, index - 0.18, f"{original:.1f}", va="center", fontsize=9)
        left.text(adapted + 2, index + 0.18, f"{adapted:.1f}", va="center", fontsize=9)
    reports = (validation, test)
    for index, report in enumerate(reports):
        interval = report.paired_interval
        lower, upper, estimate = interval.lower * 100, interval.upper * 100, interval.estimate * 100
        right.hlines(index, lower, upper, color="#465b70", linewidth=2)
        right.vlines((lower, upper), index - 0.06, index + 0.06, color="#465b70")
        right.scatter([estimate], [index], color="#d97a4d", s=45, zorder=3)
        right.text(estimate, index - 0.12, f"{estimate:.2f} [{lower:.2f}, {upper:.2f}]", ha="center", fontsize=9)
    right.axvline(0, color="#777777", linestyle="--", linewidth=1)
    right.set_yticks((0, 1), ("验证（2人）", "测试（6人）"), fontproperties=font)
    right.set_ylim(1.5, -0.6)
    right.set_xlim(min(report.paired_interval.lower for report in reports) * 100 - 8, 8)
    right.set_xlabel("适配后减适配前（CER 百分点）", fontproperties=font)
    right.set_title("按说话者配对的名义 95% 区间", fontproperties=font, pad=12)
    right.grid(axis="x", alpha=0.2)
    for axis in (left, right):
        axis.spines["top"].set_visible(False)
        axis.spines["right"].set_visible(False)
    figure.suptitle("MDSC 领域适配同条件对照", fontproperties=font, fontsize=16)
    figure.text(
        0.04,
        0.02,
        "固定说话者隔离、共享解码与计分；区间来自小样本重采样，不代表总体或临床效果。",
        fontproperties=font,
        fontsize=9,
    )
    figure.subplots_adjust(left=0.09, right=0.98, top=0.86, bottom=0.17, wspace=0.42)
    destination = test.plan.output_root / "comparison.svg"
    figure.savefig(destination, bbox_inches="tight")
    figure.savefig(destination.with_suffix(".png"), dpi=180, bbox_inches="tight")
    plt.close(figure)
    return destination
