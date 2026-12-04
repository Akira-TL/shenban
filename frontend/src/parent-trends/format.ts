import type { Period } from "../parent-overview/contracts.ts";
import { metricText, updatedText } from "../parent-overview/format.ts";
import { metricLabels, type Comparison, type TrendMetric } from "./contracts.ts";

export const number = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });

export function periodText({ start, end }: Pick<Period, "start" | "end">): string {
  return start === end ? start : `${start} 至 ${end}`;
}

export function metricLabel({ key, assessmentSource }: TrendMetric): string {
  if (assessmentSource?.metric === "wordExpression") return "词语表达";
  if (assessmentSource?.metric === "sentenceExpression") return "句子表达";
  return metricLabels[key];
}

export function assessmentText({ assessmentSource }: TrendMetric): string | null {
  if (!assessmentSource) return null;
  const { scaleTitle, scaleVersion, method } = assessmentSource;
  const scoring = method === "mean" ? "单份评估取平均分" : "单份评估计总分";
  return `${scaleTitle} · 第 ${number.format(scaleVersion)} 版 · ${scoring}`;
}

export function valueText(metric: TrendMetric): string {
  if (metric.reason === "NO_SCHEDULE") return "暂无安排";
  if (metric.reason === "NO_DURATION_DATA") return "暂无时长数据";
  if (metric.reason === "ASSESSMENT_UNAVAILABLE") return "不足以评估";
  const { unit, value } = metric;
  if (unit === "score" && value !== null) return scoreText(value);
  return metricText(metric);
}

export function scoreText(value: number): string {
  if (value !== 0 && Math.abs(value) < 0.01) {
    return value > 0 ? "小于 0.01 分" : "介于 −0.01 和 0 分之间";
  }
  return `${number.format(value)} 分`;
}

export function sampleText(metric: TrendMetric): string {
  const { assessmentSource, numerator, denominator, reportCount, sampleCount, calculationVersion } =
    metric;
  const samples = number.format(sampleCount);
  const parts = assessmentSource
    ? [
        reportCount == null ? "签发报告数暂无数据" : `签发报告 ${number.format(reportCount)} 份`,
        `评分题目 ${samples} 道`,
      ]
    : [`样本量 ${samples}`];
  if (numerator !== null && denominator !== null && denominator > 0) {
    parts.push(`已完成 ${number.format(numerator)}／${number.format(denominator)} 项`);
  }
  parts.push(calculationVersion ? `统计版本 ${calculationVersion}` : "暂无统计版本");
  return parts.join(" · ");
}

export function updateText(metric: TrendMetric): string {
  return `更新时间 ${updatedText(metric.updatedAt, metric.period.timezone)}`;
}

function signed(amount: number, unit: string): string {
  const absolute = Math.abs(amount);
  if (absolute > 0 && absolute < 0.01) {
    return `${amount > 0 ? "增加" : "减少"}小于 0.01${unit}`;
  }
  const sign = amount > 0 ? "+" : amount < 0 ? "−" : "";
  return `${sign}${number.format(absolute)}${unit}`;
}

export function deltaText({
  delta,
  deltaUnit,
}: Pick<Comparison, "delta" | "deltaUnit">): string | null {
  if (delta === null) return null;
  if (deltaUnit === "percentage_points") return signed(delta, " 个百分点");
  if (deltaUnit === "score") return signed(delta, " 分");
  if (deltaUnit === "ms" && Math.abs(delta) < 1_000 && delta !== 0) {
    return signed(delta, " 毫秒");
  }
  return signed(delta / 1_000, " 秒");
}

export function growthText<T extends Pick<Comparison, "reason" | "growthPercent">>(
  item: T,
): string {
  switch (item.reason) {
    case "BASELINE_ZERO":
      return "上期为 0，无法计算增长率";
    case "BASELINE_NEGATIVE":
      return "上期分数为负，未计算增长率";
    case "BASELINE_UNAVAILABLE":
      return "上期缺少可比较数据";
    case "CURRENT_UNAVAILABLE":
      return "本期缺少可比较数据";
    case "FUTURE_WINDOW":
      return "周期尚未结束，暂不比较";
    case null:
      return item.growthPercent === null
        ? "暂无增长率"
        : `增长率 ${signed(item.growthPercent, "%")}`;
  }
}
