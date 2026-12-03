import { isObject, isTimestamp } from "../grants/api/primitives.ts";
import { card, date, element } from "../ops-models/workspace.ts";

const resources = { cpu: "处理器", gpu: "图形处理器", storage: "存储" } as const;

function number(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0;
}

function percent(numerator: number, denominator: number): string {
  return denominator > 0
    ? `${((100 * numerator) / denominator).toLocaleString("zh-CN", { maximumFractionDigits: 2 })}%`
    : "样本不足";
}

export function failureSummary(value: unknown, start: string, end: string): string {
  if (
    !isObject(value) ||
    value.status !== "available" ||
    !Array.isArray(value.metrics) ||
    !value.metrics.length
  )
    return "当前窗口的错误率未知。";
  let boundary = Date.parse(start);
  let requests = 0;
  let failures = 0;
  for (const point of value.metrics) {
    if (
      !isObject(point) ||
      !isTimestamp(point.start) ||
      !isTimestamp(point.end) ||
      Date.parse(point.start) !== boundary ||
      !number(point.includedRequests) ||
      !number(point.successfulRequests) ||
      point.successfulRequests > point.includedRequests
    )
      return "当前窗口的错误率未知。";
    boundary = Date.parse(point.end);
    requests += point.includedRequests;
    failures += point.includedRequests - point.successfulRequests;
  }
  if (boundary !== Date.parse(end)) return "当前窗口的错误率未知。";
  return `所选服务及时间窗的错误率 ${percent(failures, requests)} · 失败 ${failures} / 纳入 ${requests} 次请求`;
}

export function metricSections(value: unknown): HTMLElement[] {
  const quality = card("识别质量");
  const success = card("服务成功率");
  const latency = card("请求延迟");
  const usage = card("资源占用");
  const points: unknown[] = isObject(value) && Array.isArray(value.metrics) ? value.metrics : [];
  for (const value of points) {
    if (!isObject(value) || !isTimestamp(value.start) || !isTimestamp(value.end)) continue;
    const period = `${date(value.start)} 至 ${date(value.end)}`;
    const scores = value.quality;
    if (
      isObject(scores) &&
      number(scores.errors) &&
      number(scores.referenceCharacters) &&
      number(scores.sampleCount) &&
      typeof scores.normalizationVersion === "string"
    ) {
      const row = element("article", "", "ops-fact");
      row.append(
        element("strong", `字符错误率 ${percent(scores.errors, scores.referenceCharacters)}`),
        element(
          "p",
          `${period} · ${scores.sampleCount} 条 · ${scores.errors} / ${scores.referenceCharacters} 字符`,
          "ops-note",
        ),
        element(
          "p",
          `规范化 ${scores.normalizationVersion} · 评测 ${String(scores.evaluationReportId)}`,
          "ops-note",
        ),
      );
      quality.append(row);
    }
    if (number(value.successfulRequests) && number(value.includedRequests)) {
      const row = element("article", "", "ops-fact");
      row.append(
        element("strong", `成功率 ${percent(value.successfulRequests, value.includedRequests)}`),
        element(
          "p",
          `${period} · ${value.successfulRequests} / ${value.includedRequests} 次纳入请求`,
          "ops-note",
        ),
      );
      if (number(value.excludedCancelled))
        row.append(element("p", `另计取消请求 ${value.excludedCancelled} 次`, "ops-note"));
      success.append(row);
    }
    const delay = value.latency;
    if (isObject(delay) && number(delay.p95Ms) && number(delay.sampleCount)) {
      const row = element("article", "", "ops-fact");
      row.append(
        element("strong", `第95百分位 ${delay.p95Ms.toLocaleString("zh-CN")} 毫秒`),
        element("p", `${period} · ${delay.sampleCount} 次实际请求`, "ops-note"),
      );
      latency.append(row);
    }
  }
  const measures: unknown[] =
    isObject(value) && Array.isArray(value.resourceUsage) ? value.resourceUsage : [];
  for (const item of measures) {
    if (
      !isObject(item) ||
      typeof item.resource !== "string" ||
      !Object.hasOwn(resources, item.resource) ||
      !number(item.percent) ||
      !number(item.sampleCount) ||
      !isTimestamp(item.measuredAt)
    )
      continue;
    usage.append(
      element(
        "p",
        `${resources[item.resource as keyof typeof resources]} ${item.percent}% · ${item.sampleCount} 次采样`,
      ),
      element("p", date(item.measuredAt), "ops-note"),
    );
  }
  for (const panel of [quality, success, latency, usage]) {
    if (panel.childElementCount === 1)
      panel.append(element("p", "当前窗口暂无足够观测。", "ops-note"));
  }
  return [quality, success, latency, usage];
}
