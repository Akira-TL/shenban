import { element } from "../grants/view/dom.ts";
import { metricGroup, type TrendMetric, type Trends } from "./contracts.ts";
import { daysInRange } from "./dates.ts";
import {
  assessmentText,
  metricLabel,
  number,
  periodText,
  sampleText,
  updateText,
  valueText,
} from "./format.ts";

type MeasuredMetric = TrendMetric & { readonly value: number };

interface Mark {
  readonly metric: MeasuredMetric;
  readonly x: number;
  readonly y: number;
  readonly startsSegment: boolean;
}

interface Axis {
  readonly min: number;
  readonly max: number;
  readonly divisor: number;
  readonly unit: string;
}

const granularityLabels = { day: "按天", week: "按周", month: "按月" } as const;
const scientificNumber = new Intl.NumberFormat("zh-CN", {
  notation: "scientific",
  maximumFractionDigits: 2,
});

function horizontal(index: number, count: number): number {
  return count === 1 ? 0.5 : 0.06 + (0.88 * index) / (count - 1);
}

function vertical(fraction: number): number {
  return 0.14 + 0.72 * (1 - fraction);
}

export function chartMarks(metrics: readonly TrendMetric[], max: number, min = 0): readonly Mark[] {
  const marks: Mark[] = [];
  const scale = Number.isFinite(max - min) ? 1 : 0.5;
  const bottom = min * scale;
  const span = max * scale - bottom;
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
      y: vertical((value * scale - bottom) / span),
      startsSegment: !previous || daysInRange(previous.period.end, metric.period.start) !== 2,
    });
    previous = point;
  }
  return marks;
}

function axisCeiling(value: number, divisor: number): number {
  const magnitude = 10 ** Math.floor(Math.log10(value / divisor));
  const limits = [1, 2, 5, 10].map((factor) => factor * magnitude * divisor);
  return limits.find((limit) => Number.isFinite(limit) && limit >= value) ?? value;
}

function axisFor(metrics: readonly TrendMetric[], unit: TrendMetric["unit"]): Axis {
  if (unit === "percent") return { min: 0, max: 100, divisor: 1, unit: "%" };
  let minimum = 0;
  let maximum = 0;
  for (const { value, assessmentSource } of metrics) {
    if (value === null) continue;
    if (assessmentSource) minimum = Math.min(minimum, value);
    maximum = Math.max(maximum, value);
  }
  if (minimum === 0) maximum = Math.max(1, maximum);
  const divisor =
    unit === "ms" && maximum >= 60_000 ? 60_000 : unit === "ms" && maximum >= 1_000 ? 1_000 : 1;
  const label =
    unit === "score" ? "分" : divisor === 60_000 ? "分钟" : divisor === 1_000 ? "秒" : "毫秒";
  return {
    min: -axisCeiling(-minimum, divisor),
    max: axisCeiling(maximum, divisor),
    divisor,
    unit: label,
  };
}

function seriesFor(series: readonly TrendMetric[]): ReadonlyMap<string, TrendMetric[]> {
  const groups = new Map<string, TrendMetric[]>();
  for (const metric of series) {
    const group = metricGroup(metric);
    const bucket = groups.get(group);
    if (bucket) bucket.push(metric);
    else groups.set(group, [metric]);
  }
  for (const [group, metrics] of groups) {
    if (!metrics.some((metric) => metric.value !== null)) groups.delete(group);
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

function dateLabels(
  metrics: readonly TrendMetric[],
  granularity: Trends["granularity"],
): HTMLElement {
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
  private selectedGroup: string | null = null;

  constructor(
    private readonly host: HTMLElement,
    private readonly pointDetails: "inline" | "dialog" = "inline",
  ) {}

  clear(resetMetric = false): void {
    this.resize?.disconnect();
    this.resize = null;
    if (resetMetric) this.selectedGroup = null;
    this.host.querySelector<HTMLDialogElement>("dialog.trends-point-dialog[open]")?.close();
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
    const buttons = new Map<string, HTMLButtonElement>();
    const select = (group: string): void => {
      const metrics = series.get(group);
      const first = metrics?.[0];
      if (!metrics || !first) return;
      this.selectedGroup = group;
      for (const [candidate, button] of buttons) {
        button.setAttribute("aria-pressed", String(candidate === group));
      }
      this.plot(area, data.granularity, first, metrics);
    };
    for (const [group, [first]] of series) {
      if (!first) continue;
      const button = element("button", "trends-metric");
      const label = element("span", "", metricLabel(first));
      const source = assessmentText(first);
      if (source) label.append(element("small", "trends-metric-source", source));
      button.append(label);
      button.type = "button";
      button.dataset.metric = first.key;
      button.addEventListener("click", () => select(group));
      buttons.set(group, button);
      tabs.append(button);
    }
    const first = series.keys().next().value;
    if (this.selectedGroup && series.has(this.selectedGroup)) select(this.selectedGroup);
    else if (first) select(first);
  }

  private plot(
    host: HTMLElement,
    granularity: Trends["granularity"],
    first: TrendMetric,
    metrics: readonly TrendMetric[],
  ): void {
    this.resize?.disconnect();
    const axis = axisFor(metrics, first.unit);
    const marks = chartMarks(metrics, axis.max, axis.min);
    const label = metricLabel(first);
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
      const value = (fraction * axis.max + (1 - fraction) * axis.min) / axis.divisor;
      const magnitude = Math.abs(value);
      const formatter =
        magnitude >= 10_000_000 || (magnitude > 0 && magnitude < 0.01) ? scientificNumber : number;
      const tick = element("span", "", formatter.format(value));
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
    const detailsId = "trends-point-detail";
    const dialog = this.pointDetails === "dialog" ? element("dialog", "trends-point-dialog") : null;
    if (dialog) {
      const title = element("h3", "", "指标详情");
      title.id = "trends-point-title";
      const close = element("button", "trends-point-close", "关闭");
      close.type = "button";
      close.addEventListener("click", () => dialog.close());
      dialog.id = detailsId;
      dialog.setAttribute("aria-labelledby", title.id);
      dialog.append(title, selection, close);
    } else {
      selection.id = detailsId;
      selection.setAttribute("role", "status");
    }
    const pins: HTMLButtonElement[] = [];
    const select = (pin: HTMLButtonElement, metric: MeasuredMetric): void => {
      for (const button of pins) button.setAttribute("aria-pressed", String(button === pin));
      const dateAndValue = `${periodText(metric.period)} · ${valueText(metric)}`;
      const source = assessmentText(metric);
      selection.replaceChildren(
        element("strong", "", source ? `${label} · ${dateAndValue}` : dateAndValue),
      );
      if (source) selection.append(element("p", "trends-muted", source));
      selection.append(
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
      pin.setAttribute("aria-controls", detailsId);
      pin.setAttribute("aria-pressed", "false");
      if (dialog) pin.setAttribute("aria-haspopup", "dialog");
      pin.addEventListener("click", () => {
        select(pin, metric);
        dialog?.showModal();
      });
      plot.append(pin);
      pins.push(pin);
    }
    const latest = marks.at(-1);
    const latestPin = pins.at(-1);
    if (!dialog && latest && latestPin) select(latestPin, latest.metric);
    frame.append(scale, plot, dateLabels(metrics, granularity));
    viewport.append(frame);
    host.replaceChildren(description, viewport, dialog ?? selection);

    const colour = getComputedStyle(host).getPropertyValue("--trend-color").trim();
    const redraw = (): void => drawLines(canvas, marks, colour);
    redraw();
    if (typeof ResizeObserver !== "undefined") {
      this.resize = new ResizeObserver(redraw);
      this.resize.observe(plot);
    }
  }
}
