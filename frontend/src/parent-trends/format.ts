import type { Metric, Period } from "../parent-overview/contracts.ts";
import { metricText, updatedText } from "../parent-overview/format.ts";
import type { Comparison } from "./contracts.ts";

export const number = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });

export function periodText({ start, end }: Period): string {
  return start === end ? start : `${start} 至 ${end}`;
}

export function valueText(metric: Metric): string {
  if (metric.reason === "NO_SCHEDULE") return "暂无安排";
  if (metric.reason === "NO_DURATION_DATA") return "暂无时长数据";
  if (metric.reason === "ASSESSMENT_UNAVAILABLE") return "不足以评估";
  if (metric.unit === "score" && metric.value !== null && metric.value > 0 && metric.value < 0.01) {
    return "小于 0.01 分";
  }
  return metricText(metric);
}

export function sampleText(metric: Metric): string {
  const { numerator, denominator, sampleCount, calculationVersion } = metric;
  const parts = [`样本量 ${number.format(sampleCount)}`];
  if (numerator !== null && denominator !== null && denominator > 0) {
    parts.push(`已完成 ${number.format(numerator)}／${number.format(denominator)} 项`);
  }
  parts.push(calculationVersion ? `统计版本 ${calculationVersion}` : "暂无统计版本");
  return parts.join(" · ");
}

export function updateText(metric: Metric): string {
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

export function deltaText({ delta, deltaUnit }: Comparison): string | null {
  if (delta === null) return null;
  if (deltaUnit === "percentage_points") return signed(delta, " 个百分点");
  if (deltaUnit === "score") return signed(delta, " 分");
  if (deltaUnit === "ms" && Math.abs(delta) < 1_000 && delta !== 0) {
    return signed(delta, " 毫秒");
  }
  return signed(delta / 1_000, " 秒");
}

export function growthText(item: Comparison): string {
  switch (item.reason) {
    case "BASELINE_ZERO":
      return "上期为 0，无法计算增长率";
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
