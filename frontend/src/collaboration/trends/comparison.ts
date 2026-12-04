import type { Metric } from "../../parent-overview/contracts.ts";
import type { Comparison } from "../../parent-trends/contracts.ts";
import { deltaText, growthText, number, valueText } from "../../parent-trends/format.ts";
import { capabilityKey, type CapabilitySeries } from "../overview/capabilities.ts";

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

interface CapabilityComparison {
  readonly series: CapabilitySeries;
  readonly current: CapabilitySeries | null;
  readonly previous: CapabilitySeries | null;
  readonly change: string;
}

function capabilityChange(current: number, previous: number): string {
  const delta = current - previous;
  const difference = Number.isFinite(delta) ? delta : null;
  let growthPercent = null;
  if (previous > 0) {
    const ratio = difference === null ? current / previous - 1 : difference / previous;
    if (Number.isFinite(ratio * 100)) growthPercent = ratio * 100;
  }
  const reason = previous < 0 ? "BASELINE_NEGATIVE" : previous === 0 ? "BASELINE_ZERO" : null;
  return [
    deltaText({ delta: difference, deltaUnit: "score" }) ?? "分差超出可显示范围",
    growthText({ reason, growthPercent }),
  ].join(" · ");
}

export function compareCapabilities(
  current: readonly CapabilitySeries[],
  previous: readonly CapabilitySeries[],
  complete: boolean,
): readonly CapabilityComparison[] {
  const remaining = new Map(previous.map((series) => [capabilityKey(series), series]));
  const rows = current.map<CapabilityComparison>((series) => {
    const key = capabilityKey(series);
    const baseline = remaining.get(key) ?? null;
    remaining.delete(key);
    let change = "上期缺少同口径数据";
    if (baseline) {
      change = complete
        ? capabilityChange(series.summary.value, baseline.summary.value)
        : "本期尚未结束，暂不比较。";
    }
    return { series, current: series, previous: baseline, change };
  });
  for (const series of remaining.values()) {
    rows.push({ series, current: null, previous: series, change: "本期缺少同口径数据" });
  }
  return rows;
}
