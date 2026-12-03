import { isObject, isTimestamp, isUuid, sameId } from "../grants/api/primitives.ts";
import { card, date, element } from "../ops-models/workspace.ts";
import { exactTime, exactWindow } from "./filters.ts";

const resources = { cpu: "处理器", gpu: "图形处理器", storage: "存储" } as const;

function number(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0;
}

function count(value: unknown): value is number {
  return number(value) && Number.isSafeInteger(value);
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

interface MonitoringScope {
  readonly modelVersionId: string | null;
}

function fact(title: string, ...notes: string[]): HTMLElement {
  const item = element("article", "", "ops-fact");
  item.append(element("strong", title), ...notes.map((note) => element("p", note, "ops-note")));
  return item;
}

function explain(panel: HTMLElement, text: string, hasModelVersion = true): void {
  const detail = element("details");
  detail.append(element("summary", "查看统计口径"), element("p", text, "ops-note"));
  panel.firstElementChild?.after(detail);
  if (!hasModelVersion) detail.after(element("p", "接口未报告此指标的独立模型版本。", "ops-note"));
}

export function metricSections(value: unknown, scope?: MonitoringScope): HTMLElement[] {
  const quality = card("识别质量");
  const success = card("服务成功率");
  const latency = card("请求延迟");
  const usage = card("资源占用");
  const points: unknown[] = isObject(value) && Array.isArray(value.metrics) ? value.metrics : [];
  const isCount = scope ? count : number;
  for (const value of points) {
    if (!isObject(value) || !isTimestamp(value.start) || !isTimestamp(value.end)) continue;
    const period = scope
      ? exactWindow({ start: value.start, end: value.end })
      : `${date(value.start)} 至 ${date(value.end)}`;
    const scores = value.quality;
    if (
      isObject(scores) &&
      isCount(scores.errors) &&
      isCount(scores.referenceCharacters) &&
      isCount(scores.sampleCount) &&
      typeof scores.normalizationVersion === "string" &&
      (!scope ||
        (scores.sampleCount > 0 &&
          scores.referenceCharacters > 0 &&
          (!scope.modelVersionId ||
            (isUuid(scores.modelVersionId) &&
              sameId(scores.modelVersionId, scope.modelVersionId)))))
    ) {
      const title = `字符错误率 ${percent(scores.errors, scores.referenceCharacters)}`;
      if (scope) {
        const proof = [
          `模型版本 ${isUuid(scores.modelVersionId) ? scores.modelVersionId : "未返回或无法核对"}`,
          `评测报告 ${isUuid(scores.evaluationReportId) ? scores.evaluationReportId : "未返回或无法核对"}`,
          `规范化版本 ${scores.normalizationVersion}`,
        ];
        quality.append(
          fact(
            title,
            period,
            `有标签评测样本 ${scores.sampleCount} 条 · ${scores.errors} 个错误 / ${scores.referenceCharacters} 个参考字符`,
            ...proof,
          ),
        );
      } else {
        quality.append(
          fact(
            title,
            `${period} · ${scores.sampleCount} 条 · ${scores.errors} / ${scores.referenceCharacters} 字符`,
            `规范化 ${scores.normalizationVersion} · 评测 ${String(scores.evaluationReportId)}`,
          ),
        );
      }
    } else if (scope) {
      quality.append(fact("未返回可核对的带标注评测", period));
    }
    if (
      isCount(value.successfulRequests) &&
      isCount(value.includedRequests) &&
      (!scope || value.successfulRequests <= value.includedRequests)
    ) {
      const title =
        scope && value.includedRequests === 0
          ? "成功率无法计算"
          : `成功率 ${percent(value.successfulRequests, value.includedRequests)}`;
      const included = `${value.successfulRequests} / ${value.includedRequests} 次纳入请求`;
      const notes = scope ? [period, `成功 ${included}`] : [`${period} · ${included}`];
      if (isCount(value.excludedCancelled))
        notes.push(`另计取消请求 ${value.excludedCancelled} 次`);
      else if (scope) notes.push("取消请求数未返回。");
      success.append(fact(title, ...notes));
    } else if (scope) {
      success.append(fact("未返回可核对的成功数或纳入请求数", period));
    }
    const delay = value.latency;
    if (
      isObject(delay) &&
      number(delay.p95Ms) &&
      isCount(delay.sampleCount) &&
      (!scope || (delay.sampleCount > 0 && delay.method === "per_request_nearest_rank"))
    ) {
      const title = scope
        ? `第 95 百分位 ${delay.p95Ms} 毫秒`
        : `第95百分位 ${delay.p95Ms.toLocaleString("zh-CN")} 毫秒`;
      latency.append(fact(title, `${period} · ${delay.sampleCount} 次实际请求`));
    } else if (scope) {
      latency.append(fact("未返回可核对的时延分位数或样本量", period));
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
      !(scope ? count(item.sampleCount) : number(item.sampleCount)) ||
      !isTimestamp(item.measuredAt) ||
      (scope && (item.percent > 100 || !item.sampleCount))
    )
      continue;
    const title = `${resources[item.resource as keyof typeof resources]} ${item.percent}%`;
    if (scope) {
      usage.append(
        fact(title, `测量时刻 ${exactTime(item.measuredAt)} · ${item.sampleCount} 次采样`),
      );
    } else {
      usage.append(
        element("p", `${title} · ${item.sampleCount} 次采样`),
        element("p", date(item.measuredAt), "ops-note"),
      );
    }
  }
  for (const panel of [quality, success, latency, usage]) {
    if (panel.childElementCount === 1)
      panel.append(
        element("p", scope ? "此查询时段未返回该项观测。" : "当前窗口暂无足够观测。", "ops-note"),
      );
  }
  if (scope) {
    explain(quality, "字符错误率按错误数除以参考字符数计算，样本量和模型版本取自该窗口的评测。");
    explain(success, "成功率按成功请求数除以纳入请求数计算。取消请求另列。", false);
    explain(latency, "使用最近秩法。将实际耗时升序排列，取第 ⌈0.95 × 样本数⌉ 个值。", false);
    explain(usage, "资源占用以接口返回的测量时刻和采样数为准。接口未提供采样区间。", false);
  }
  return [quality, success, latency, usage];
}
