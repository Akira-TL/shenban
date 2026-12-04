import { isObject, isRevision, isTimestamp, isUuid } from "../grants/api/primitives.ts";
import { date, element } from "./workspace.ts";

const resourceNames = { gpu: "GPU 占用率", cpu: "CPU 占用率", storage: "存储使用率" } as const;
type Resource = keyof typeof resourceNames;

interface QualityObservation {
  readonly key: string;
  readonly start: string;
  readonly end: string;
  readonly sampleCount: number;
  readonly errors: number;
  readonly referenceCharacters: number;
  readonly normalization: string;
}

interface ResourceObservation {
  readonly percent: number;
  readonly measuredAt: string;
  readonly sampleCount: number;
}

const percentage = new Intl.NumberFormat("zh-CN", { style: "percent", maximumFractionDigits: 2 });
const tickDate = new Intl.DateTimeFormat("zh-CN", { month: "numeric", day: "numeric" });

export function readQuality(response: unknown): QualityObservation[] {
  if (!isObject(response) || !Array.isArray(response.metrics)) return [];
  const points: QualityObservation[] = [];
  const metrics: readonly unknown[] = response.metrics;
  for (const bucket of metrics) {
    if (!isObject(bucket) || !isTimestamp(bucket.start) || !isTimestamp(bucket.end)) continue;
    const quality = bucket.quality;
    if (
      !isObject(quality) ||
      !isUuid(quality.modelVersionId) ||
      !isUuid(quality.datasetVersionId) ||
      !isUuid(quality.cohortRef) ||
      !isRevision(quality.sampleCount) ||
      quality.sampleCount === 0 ||
      !isRevision(quality.errors) ||
      !isRevision(quality.referenceCharacters) ||
      quality.referenceCharacters === 0 ||
      typeof quality.normalizationVersion !== "string" ||
      Date.parse(bucket.end) <= Date.parse(bucket.start)
    )
      continue;
    points.push({
      key: [
        quality.modelVersionId,
        quality.datasetVersionId,
        quality.cohortRef,
        quality.normalizationVersion,
      ].join("/"),
      start: bucket.start,
      end: bucket.end,
      sampleCount: quality.sampleCount,
      errors: quality.errors,
      referenceCharacters: quality.referenceCharacters,
      normalization: quality.normalizationVersion,
    });
  }
  return points.sort((left, right) => Date.parse(left.end) - Date.parse(right.end));
}

function rate(point: QualityObservation): number {
  return point.errors / point.referenceCharacters;
}

function observationDetails(point: QualityObservation): string {
  const chars = `${point.errors} 个错误 / ${point.referenceCharacters} 个参考字符`;
  const counts = `${point.sampleCount} 条样本 · ${chars}`;
  return `${counts} · 规范化版本 ${point.normalization}`;
}

export function qualitySummary(point: QualityObservation): HTMLElement {
  const summary = element("div", "", "ops-quality");
  summary.append(
    element("p", percentage.format(rate(point)), "ops-quality-value"),
    element("p", "最近一次可核对窗口的字符错误率", "ops-note"),
    element("p", `${date(point.start)} 至 ${date(point.end)}`, "ops-note"),
    element("p", observationDetails(point), "ops-note"),
  );
  return summary;
}

export function qualityTrend(observations: readonly QualityObservation[]): HTMLElement | null {
  const latest = observations.at(-1);
  if (!latest) return null;
  const series = observations.filter(({ key }) => key === latest.key);
  const times = series.map(({ end }) => Date.parse(end));
  const start = times[0] ?? 0;
  const end = times.at(-1) ?? start;
  if (start === end) return null;

  const figure = element("figure", "", "ops-quality-trend");
  const plot = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  plot.setAttribute("viewBox", "0 0 400 110");
  plot.setAttribute("preserveAspectRatio", "none");
  plot.setAttribute("aria-hidden", "true");
  const ceiling = Math.max(0.01, ...series.map(rate));
  const marks = series.map((point) => ({
    point,
    x: 8 + (384 * (Date.parse(point.end) - start)) / (end - start),
    y: 100 - (90 * rate(point)) / ceiling,
  }));
  const add = (name: "line" | "circle", attributes: readonly (readonly [string, number])[]) => {
    const node = document.createElementNS(plot.namespaceURI, name);
    for (const [attribute, value] of attributes) node.setAttribute(attribute, String(value));
    plot.append(node);
  };
  for (const [index, mark] of marks.entries()) {
    const previous = marks[index - 1];
    if (previous && Date.parse(previous.point.end) === Date.parse(mark.point.start))
      add("line", [
        ["x1", previous.x],
        ["y1", previous.y],
        ["x2", mark.x],
        ["y2", mark.y],
      ]);
    add("circle", [
      ["cx", mark.x],
      ["cy", mark.y],
      ["r", 3],
    ]);
  }
  const caption = element("figcaption", "", "ops-trend-caption");
  caption.append(element("span", tickDate.format(start)), element("span", tickDate.format(end)));
  const proof = element("details");
  const list = element("ol", "", "ops-trend-observations");
  for (const point of series) {
    const row = element("li");
    row.append(
      element(
        "strong",
        `${date(point.start)} 至 ${date(point.end)} · ${percentage.format(rate(point))}`,
      ),
      element("p", observationDetails(point), "ops-note"),
    );
    list.append(row);
  }
  proof.append(element("summary", "查看趋势数据点"), list);
  const axis = element("div", "", "ops-trend-axis");
  axis.append(element("span", percentage.format(ceiling)), element("span", "0%"));
  axis.setAttribute("aria-hidden", "true");
  const frame = element("div", "", "ops-trend-frame");
  frame.append(axis, plot);
  figure.append(frame, caption, proof);
  return figure;
}

export function resourceUsage(response: unknown): HTMLElement {
  const measures: readonly unknown[] =
    isObject(response) && Array.isArray(response.resourceUsage) ? response.resourceUsage : [];
  const latest = new Map<Resource, ResourceObservation>();
  for (const entry of measures) {
    if (
      !isObject(entry) ||
      typeof entry.resource !== "string" ||
      !Object.hasOwn(resourceNames, entry.resource) ||
      typeof entry.percent !== "number" ||
      !Number.isFinite(entry.percent) ||
      entry.percent < 0 ||
      entry.percent > 100 ||
      !isTimestamp(entry.measuredAt) ||
      !isRevision(entry.sampleCount) ||
      entry.sampleCount === 0
    )
      continue;
    const resource = entry.resource as Resource;
    const prior = latest.get(resource);
    if (!prior || Date.parse(entry.measuredAt) > Date.parse(prior.measuredAt)) {
      latest.set(resource, {
        percent: entry.percent,
        measuredAt: entry.measuredAt,
        sampleCount: entry.sampleCount,
      });
    }
  }
  const usage = element("dl", "", "ops-resources");
  for (const resource of Object.keys(resourceNames) as Resource[]) {
    const item = element("div");
    const name = resourceNames[resource];
    item.append(element("dt", name));
    const measure = latest.get(resource);
    if (!measure) item.append(element("dd", "暂无采样", "ops-note"));
    else {
      const reading = element("dd", percentage.format(measure.percent / 100));
      const meter = element("meter");
      meter.max = 100;
      meter.value = measure.percent;
      meter.setAttribute("aria-label", name);
      reading.prepend(meter);
      item.append(
        reading,
        element("dd", `${date(measure.measuredAt)} · ${measure.sampleCount} 次采样`, "ops-note"),
      );
    }
    usage.append(item);
  }
  return usage;
}
