import type { Metric } from "./contracts.ts";

const number = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });

function duration(milliseconds: number): string {
  const seconds = Math.floor(milliseconds / 1000);
  if (milliseconds === 0) return "0 秒";
  if (seconds === 0) return "不足 1 秒";
  if (seconds < 60) return `${seconds} 秒`;
  const minutes = number.format(Math.floor(seconds / 60));
  const remainder = seconds % 60;
  return remainder ? `${minutes} 分 ${remainder} 秒` : `${minutes} 分钟`;
}

export function metricText(metric: Metric): string {
  if (metric.key === "trainingCompletionRate" && metric.denominator === 0) return "暂无安排";
  if (metric.value === null) {
    return metric.reason === "ASSESSMENT_UNAVAILABLE" ? "暂无评估" : "暂无数据";
  }
  if (metric.unit === "ms") return duration(metric.value);
  if (metric.unit === "percent") {
    if (metric.value > 0 && metric.value < 0.01) return "小于 0.01%";
    return `${number.format(metric.value)}%`;
  }
  return `${number.format(metric.value)} 分`;
}

export function updatedText(timestamp: string, timezone: string): string {
  return new Intl.DateTimeFormat("zh-CN", {
    timeZone: timezone,
    dateStyle: "short",
    timeStyle: "medium",
    hourCycle: "h23",
  }).format(new Date(timestamp));
}
