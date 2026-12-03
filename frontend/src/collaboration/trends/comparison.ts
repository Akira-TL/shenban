import type { Metric } from "../../parent-overview/contracts.ts";
import type { Comparison } from "../../parent-trends/contracts.ts";
import { deltaText, growthText, number, valueText } from "../../parent-trends/format.ts";

const percent = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 1 });

export function completionText(metric: Metric): string {
  if (metric.value === null) return valueText(metric);
  if (metric.value > 0 && metric.value < 0.05) return "小于 0.1%";
  return `${percent.format(metric.value)}%`;
}

export function taskCount(value: number | null): string {
  return value === null ? "暂无数据" : `${number.format(value)} 项`;
}

export function metricDetails(metric: Metric): string {
  const { sampleCount, numerator, denominator, calculationVersion } = metric;
  const parts = [`样本量 ${number.format(sampleCount)}`];
  if (numerator !== null) parts.push(`分子 ${number.format(numerator)}`);
  if (denominator !== null) parts.push(`分母 ${number.format(denominator)}`);
  if (calculationVersion) parts.push(`统计版本 ${calculationVersion}`);
  return parts.join(" · ");
}

export function changeText(current: Metric, baseline: Metric, today: string): string {
  if (current.period.end > today) return "本期尚未结束，暂不比较。";
  if (current.value === null) return "本期缺少可比较数据。";
  if (baseline.value === null) return "上期缺少可比较数据。";
  if (
    current.unit !== baseline.unit ||
    current.calculationVersion === null ||
    current.calculationVersion !== baseline.calculationVersion
  )
    return "未取得同一统计口径的指标。";

  const delta = current.value - baseline.value;
  const growth = baseline.value === 0 ? null : (delta / baseline.value) * 100;
  const comparison: Comparison = {
    key: current.key,
    current,
    baseline,
    delta,
    deltaUnit: current.unit === "percent" ? "percentage_points" : current.unit,
    growthPercent: growth !== null && Number.isFinite(growth) ? growth : null,
    reason: baseline.value === 0 ? "BASELINE_ZERO" : null,
  };
  return [deltaText(comparison), growthText(comparison)].join(" · ");
}
