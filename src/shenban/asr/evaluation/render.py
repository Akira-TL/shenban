from shenban.asr.evaluation.comparison import ComparisonCase, ComparisonReport


def cell(text: str) -> str:
    value = text.replace("\n", " ").replace("|", "\\|").replace("`", "\\`")
    return value if len(value) <= 100 else value[:100] + "…（截断展示）"


def case_table(cases: tuple[ComparisonCase, ...]) -> list[str]:
    if not cases:
        return ["没有此类样本。", ""]
    lines = [
        "| 录音 | 参考文本 | 原始预测 | 适配预测 | 编辑错误数 |",
        "| --- | --- | --- | --- | ---: |",
    ]
    for item in cases:
        lines.append(
            f"| `{item.sample_id}` | {cell(item.reference)} | {cell(item.before_prediction)} | "
            f"{cell(item.after_prediction)} | {item.before_errors} → {item.after_errors} |"
        )
    return lines + [""]


def render_report(validation: ComparisonReport, test: ComparisonReport) -> str:
    adapter = test.after_run.adapter
    if adapter is None:
        raise ValueError("报告需要选定的适配模型")
    lines = [
        "# 共用识别模型领域适配同条件评估",
        "",
        f"权重来源：`{adapter.directory}`，最佳验证检查点：`{adapter.training.selected_checkpoint}`。"
        f"训练器完成 {adapter.training.global_step} 步；权重依据验证结果选择，最终测试未用于调参。",
        "",
        "## 整体结果",
        "",
        "| 划分 | 录音数 | 说话者数 | 原始 CER | 适配 CER | 下降百分点 | 相对错误降低 | CER 变化区间（百分点） |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for label, report in (("验证", validation), ("测试", test)):
        interval = report.paired_interval
        relative = (
            f"{report.relative_error_reduction * 100:.2f}%" if report.relative_error_reduction is not None else "不适用"
        )
        lines.append(
            f"| {label} | {report.samples} | {len(report.speakers)} | {report.before.cer * 100:.2f}% | "
            f"{report.after.cer * 100:.2f}% | {report.improvement_percentage_points:.2f} | {relative} | "
            f"[{interval.lower * 100:.2f}, {interval.upper * 100:.2f}] |"
        )
    lines += [
        "",
        "区间统计为适配后 CER 减适配前 CER，负值表示错误减少。"
        f"名义置信水平 {test.plan.confidence_level * 100:.0f}%，按说话者成对重采样 {test.plan.resamples:,} 次，"
        f"种子 {test.plan.seed}。不能把同一人的多条录音当作独立参与者；当前小样本也不是总体随机样本。",
        "",
        "## 测试说话者点估计",
        "",
        "| 说话者 | 录音数 | 原始 CER | 适配 CER | 下降百分点 |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for item in test.speakers:
        lines.append(
            f"| `{item.paired.speaker_id}` | {item.paired.samples} | {item.before_cer * 100:.2f}% | "
            f"{item.after_cer * 100:.2f}% | {item.improvement_percentage_points:.2f} |"
        )
    lines += [
        "",
        "## 样本变化与文本覆盖",
        "",
        f"测试中编辑错误减少 {test.improved_recordings} 条、不变 {test.unchanged_recordings} 条、"
        f"增加 {test.regressed_recordings} 条。"
        f"规范化后整句匹配由 {test.before_exact_matches} 条变为 {test.after_exact_matches} 条；"
        f"新增匹配 {test.gained_exact_matches} 条，失去原有匹配 {test.lost_exact_matches} 条。",
        "",
        "| 参考文本与 MDSC 训练文本的关系 | 录音数 | 原始 CER | 适配 CER |",
        "| --- | ---: | ---: | ---: |",
    ]
    for label, subset in (("训练中出现过", test.seen_training_text), ("训练中未出现过", test.unseen_training_text)):
        if subset is not None:
            lines.append(
                f"| {label} | {subset.samples} | {subset.before.cer * 100:.2f}% | {subset.after.cer * 100:.2f}% |"
            )
    lines += [
        "",
        "这里仅区分本轮 MDSC 参考文本覆盖，不证明基础模型从未见过类似材料，也不代表自由对话评估。",
        "",
        "## 改善案例",
        "",
    ]
    lines += case_table(test.improved_cases)
    lines += ["## 回归案例", ""] + case_table(test.regression_cases)
    lines += [
        "展示按编辑错误数变化排序，同分按录音标识排序，不只挑选成功案例。长预测仅在表格截断，原文保存在本地逐条输出。",
        "",
        "## 条件与适用范围",
        "",
        f"两模型共用底座 `{test.before_run.model.repo_id}@{test.before_run.model.revision}`，"
        f"数据版本 `{test.before_run.data.dataset_version}`，同一说话者划分、处理器、"
        f"批次 {test.before_run.batch_size}、中文单束解码、最多 {test.before_run.model.max_new_tokens} 个新词元、"
        f"FP32 权重与显式 FP16 计算，以及 `{test.before_run.normalization_version}` 计分。",
        "",
        "原生训练器的检查点选择统计与共享评估路径存在已记录的精度作用范围差异；"
        "本表只使用相同共享路径的适配前后结果，不将其混作原生训练器分数。",
        "",
        "当前只覆盖 MDSC 成人普通话短句和指令，不能据此验收儿童、自由对话、跨日个人适配、发音诊断或音色重建。"
        "识别候选未经校准及确认，不自动播报为用户已确认的表达。",
        "",
        f"原始逐条预测：`{test.plan.baseline_root}`；适配逐条预测：`{test.plan.adapted_root}`。"
        f"配对统计与完整案例：`{test.plan.output_root}`。当前仅用于非商业研究，没有发布或部署权重。",
        "",
    ]
    return "\n".join(lines)
