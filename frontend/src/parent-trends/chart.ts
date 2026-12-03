import { element } from "../grants/view/dom.ts";
import type { Metric, MetricKey } from "../parent-overview/contracts.ts";
import { metricLabels, type Trends } from "./contracts.ts";
import { daysInRange } from "./dates.ts";
import { number, periodText, sampleText, updateText, valueText } from "./format.ts";

type MeasuredMetric = Metric & { readonly value: number };

interface Mark {
  readonly metric: MeasuredMetric;
  readonly x: number;
  readonly y: number;
  readonly startsSegment: boolean;
}

interface Axis {
  readonly max: number;
  readonly divisor: number;
  readonly unit: string;
}

const granularityLabels = { day: "按天", week: "按周", month: "按月" } as const;

function horizontal(index: number, count: number): number {
  return count === 1 ? 0.5 : 0.06 + (0.88 * index) / (count - 1);
}

function vertical(fraction: number): number {
  return 0.14 + 0.72 * (1 - fraction);
}

export function chartMarks(metrics: readonly Metric[], max: number): readonly Mark[] {
  const marks: Mark[] = [];
  let previous: MeasuredMetric | null = null;
  for (const [index, metric] of metrics.entries()) {
    const { value } = metric;
    if (value === null) {
      previous = null;
      continue;
    }
    const point = { ...metric, value };
    marks.push({
      metric: point,
      x: horizontal(index, metrics.length),
      y: vertical(value / max),
      startsSegment: !previous || daysInRange(previous.period.end, metric.period.start) !== 2,
    });
    previous = point;
  }
  return marks;
}

function axisFor(metrics: readonly Metric[], unit: Metric["unit"]): Axis {
  if (unit === "percent") return { max: 100, divisor: 1, unit: "%" };
  const maximum = Math.max(1, ...metrics.map((metric) => metric.value ?? 0));
  const divisor =
    unit === "ms" && maximum >= 60_000 ? 60_000 : unit === "ms" && maximum >= 1_000 ? 1_000 : 1;
  const magnitude = 10 ** Math.floor(Math.log10(maximum / divisor));
  const top = [1, 2, 5, 10].find((factor) => factor * magnitude * divisor >= maximum);
  const label =
    unit === "score" ? "分" : divisor === 60_000 ? "分钟" : divisor === 1_000 ? "秒" : "毫秒";
  return { max: top === undefined ? maximum : top * magnitude * divisor, divisor, unit: label };
}

function seriesFor(series: readonly Metric[]): ReadonlyMap<MetricKey, Metric[]> {
  const groups = new Map<MetricKey, Metric[]>();
  for (const metric of series) {
    const bucket = groups.get(metric.key);
    if (bucket) bucket.push(metric);
    else groups.set(metric.key, [metric]);
  }
  for (const [key, metrics] of groups) {
    if (!metrics.some((metric) => metric.value !== null)) groups.delete(key);
  }
  return groups;
}

function drawLines(canvas: HTMLCanvasElement, marks: readonly Mark[], colour: string): void {
  const { width, height } = canvas.getBoundingClientRect();
  if (!width || !height) return;
  const scale = Math.min(window.devicePixelRatio || 1, 3);
  canvas.width = Math.round(width * scale);
  canvas.height = Math.round(height * scale);
  const context = canvas.getContext("2d");
  if (!context) return;
  context.scale(scale, scale);
  context.lineWidth = 2;
  context.lineCap = "round";
  context.lineJoin = "round";
  context.strokeStyle = colour;
  context.beginPath();
  for (const { x, y, startsSegment } of marks) {
    if (startsSegment) context.moveTo(x * width, y * height);
    else context.lineTo(x * width, y * height);
  }
  context.stroke();
}

function dateLabels(metrics: readonly Metric[], granularity: Trends["granularity"]): HTMLElement {
  const row = element("div", "trends-axis-dates");
  row.setAttribute("aria-hidden", "true");
  const last = metrics.length - 1;
  const indices = new Set([0, Math.round(last / 3), Math.round((last * 2) / 3), last]);
  for (const index of indices) {
    const start = metrics[index]?.period.start;
    if (!start) continue;
    const label = granularity === "month" ? start.slice(0, 7) : start.slice(5).replace("-", "/");
    const tick = element("span", "", label);
    tick.style.left = `${horizontal(index, metrics.length) * 100}%`;
    row.append(tick);
  }
  return row;
}

export class TrendChart {
  private resize: ResizeObserver | null = null;
  private key: MetricKey | null = null;

  constructor(private readonly host: HTMLElement) {}

  clear(resetMetric = false): void {
    this.resize?.disconnect();
    this.resize = null;
    if (resetMetric) this.key = null;
    this.host.replaceChildren();
  }

  show(data: Trends): void {
    this.clear();
    const series = seriesFor(data.series);
    if (series.size === 0) {
      this.host.append(element("p", "trends-empty", "这一周期暂无可绘制的趋势数据。"));
      return;
    }

    const tabs = element("div", "trends-metrics");
    tabs.setAttribute("role", "group");
    tabs.setAttribute("aria-label", "趋势指标");
    const area = element("div", "trends-chart-area");
    this.host.append(tabs, area);
    const buttons = new Map<MetricKey, HTMLButtonElement>();
    const select = (key: MetricKey): void => {
      const metrics = series.get(key);
      const first = metrics?.[0];
      if (!metrics || !first) return;
      this.key = key;
      for (const [candidate, button] of buttons) {
        button.setAttribute("aria-pressed", String(candidate === key));
      }
      this.plot(area, data.granularity, first, metrics);
    };
    for (const key of series.keys()) {
      const button = element("button", "trends-metric", metricLabels[key]);
      button.type = "button";
      button.dataset.metric = key;
      button.addEventListener("click", () => select(key));
      buttons.set(key, button);
      tabs.append(button);
    }
    const first = series.keys().next().value;
    if (this.key && series.has(this.key)) select(this.key);
    else if (first) select(first);
  }

  private plot(
    host: HTMLElement,
    granularity: Trends["granularity"],
    first: Metric,
    metrics: readonly Metric[],
  ): void {
    this.resize?.disconnect();
    const axis = axisFor(metrics, first.unit);
    const marks = chartMarks(metrics, axis.max);
    const label = metricLabels[first.key];
    host.dataset.metric = first.key;

    const viewport = element("div", "trends-viewport");
    const frame = element("div", "trends-frame");
    if (metrics.length > 7) frame.style.minWidth = `${56 + metrics.length * 32}px`;
    const scale = element("div", "trends-scale");
    scale.setAttribute("aria-hidden", "true");
    const plot = element("div", "trends-plot");
    plot.setAttribute("role", "group");
    plot.setAttribute("aria-label", `${label}数据点`);
    for (const fraction of [1, 0.5, 0]) {
      const tick = element("span", "", number.format((fraction * axis.max) / axis.divisor));
      tick.style.top = `${vertical(fraction) * 100}%`;
      const line = element("div", "trends-gridline");
      line.style.top = tick.style.top;
      scale.append(tick);
      plot.append(line);
    }

    const canvas = element("canvas", "trends-canvas");
    canvas.setAttribute("aria-hidden", "true");
    plot.append(canvas);
    const description = element(
      "p",
      "trends-muted",
      `${granularityLabels[granularity]} · 单位 ${axis.unit}`,
    );
    const selection = element("div", "trends-point-detail");
    selection.id = "trends-point-detail";
    selection.setAttribute("role", "status");
    const pins: HTMLButtonElement[] = [];
    const select = (pin: HTMLButtonElement, metric: MeasuredMetric): void => {
      for (const button of pins) button.setAttribute("aria-pressed", String(button === pin));
      selection.replaceChildren(
        element("strong", "", `${periodText(metric.period)} · ${valueText(metric)}`),
        element("p", "trends-muted", sampleText(metric)),
        element("p", "trends-muted", updateText(metric)),
      );
    };
    for (const { metric, x, y } of marks) {
      const pin = element("button", "trends-point");
      pin.type = "button";
      pin.style.left = `${x * 100}%`;
      pin.style.top = `${y * 100}%`;
      pin.setAttribute(
        "aria-label",
        `${label}，${periodText(metric.period)}，${valueText(metric)}`,
      );
      pin.setAttribute("aria-controls", selection.id);
      pin.setAttribute("aria-pressed", "false");
      pin.addEventListener("click", () => select(pin, metric));
      plot.append(pin);
      pins.push(pin);
    }
    const latest = marks.at(-1);
    const latestPin = pins.at(-1);
    if (latest && latestPin) select(latestPin, latest.metric);
    frame.append(scale, plot, dateLabels(metrics, granularity));
    viewport.append(frame);
    host.replaceChildren(description, viewport, selection);

    const colour = getComputedStyle(host).getPropertyValue("--trend-color").trim();
    const redraw = (): void => drawLines(canvas, marks, colour);
    redraw();
    if (typeof ResizeObserver !== "undefined") {
      this.resize = new ResizeObserver(redraw);
      this.resize.observe(plot);
    }
  }
}
