import {
  errorKinds,
  type Analysis,
  type AnalysisVersion,
  type ErrorKind,
  type ErrorMetric,
  type PhonemeMetric,
} from "./contracts.ts";

const number = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });
const percent = new Intl.NumberFormat("zh-CN", { style: "percent", maximumFractionDigits: 1 });
const errorLabels: Record<ErrorKind, string> = {
  substitution: "替换",
  omission: "遗漏",
  addition: "添加",
};
const missingErrorText = {
  ERROR_TYPES_UNAVAILABLE: "当前暂无可用于统计下列错误类型的分类证据。",
  NO_RESULTS: "所选周期内暂无该版本的分类记录。",
  INSUFFICIENT_SAMPLES: "已分类录音数量不足，暂无法报告错误次数。",
} as const;

export function summary(data: Analysis): string {
  switch (data.reason) {
    case "ASSESSMENT_UNAVAILABLE":
      return "当前暂无可核验的发音分析口径。";
    case "NO_RESULTS":
      return "这个周期暂无符合适用范围的发音评估。";
    case "INCOMPARABLE_VERSIONS":
      return "这个周期含不同算法版本或分析口径。可选择一个版本单独查看。";
    case "INSUFFICIENT_SAMPLES":
      return data.score
        ? `当前版本有 ${data.sampleCount} 条有效录音，至少需要 ${data.score.minimumSamples} 条才能汇总。`
        : "当前版本有效录音数量不足。";
    default:
      return "按每条有效录音等权计算本期练习平均分。";
  }
}

export function overall(data: Analysis): string {
  const score = data.score;
  if (!score || score.value === null) return "";
  const minimum = number.format(score.scaleMin);
  const maximum = number.format(score.scaleMax);
  return `${number.format(score.value)} · ${score.scaleLabel}（${minimum} 至 ${maximum}）`;
}

function entry(text: string): HTMLLIElement {
  const row = document.createElement("li");
  row.textContent = text;
  return row;
}

export function errorSummary({ errors, errorReason }: Analysis): string {
  const message =
    errorReason === null ? "次数按本期已分类录音中的记录汇总。" : missingErrorText[errorReason];
  const first = errors[0];
  if (!first) return message;
  const samples = number.format(first.sampleCount);
  const minimum = number.format(first.minimumSamples);
  return `${message} 已分类录音 ${samples} 条，汇总至少需要 ${minimum} 条。`;
}

export function errorRows(errors: readonly ErrorMetric[]): readonly HTMLLIElement[] {
  return errorKinds.map((kind) => {
    const row = entry(errorLabels[kind]);
    const metric = errors.find((item) => item.kind === kind);
    if (metric) {
      const occurrences = document.createElement("p");
      occurrences.textContent =
        metric.count === null ? "暂无可报告次数" : `实际记录 ${number.format(metric.count)} 次`;
      row.append(occurrences);
    }
    return row;
  });
}

export function proof(data: Analysis, version: AnalysisVersion): readonly HTMLLIElement[] {
  const format = new Intl.DateTimeFormat("zh-CN", {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: data.period.timezone,
  });
  return [
    entry(`模型 ${version.modelLabel} · ${version.algorithmVersion}`),
    entry(`发音评估规则 ${version.policyVersionId}`),
    entry(`适用性验证 ${version.validationReportId}`),
    entry(`专业批准 ${version.professionalApprovalId}`),
    entry(`汇总批准 ${version.analysisApprovalId}`),
    entry(`最近一次纳入评估 ${format.format(new Date(version.latestEvaluatedAt))}`),
  ];
}

export function phonemeRow(point: PhonemeMetric): HTMLLIElement {
  const item = document.createElement("li");
  const details = document.createElement("details");
  const title = document.createElement("summary");
  const target = document.createElement("strong");
  target.textContent = point.phoneme;
  const status = document.createElement("span");
  status.textContent =
    point.value === null
      ? point.reason === "NO_RESULTS"
        ? "暂无结果"
        : "样本不足"
      : `需再练比例 ${percent.format(point.value)}`;
  title.append(target, status);
  const basis = document.createElement("p");
  basis.textContent =
    point.needsPracticeCount === null
      ? `有效录音 ${point.sampleCount} 条，至少需要 ${point.minimumSamples} 条。`
      : `${point.needsPracticeCount} / ${point.sampleCount} 条有效录音含该音素的需再练片段。`;
  details.append(title, basis);
  if (point.value !== null) {
    const meter = document.createElement("meter");
    meter.min = 0;
    meter.max = 1;
    meter.value = point.value;
    meter.setAttribute("aria-label", `${point.phoneme} 需再练比例`);
    details.append(meter);
  }
  item.append(details);
  return item;
}
