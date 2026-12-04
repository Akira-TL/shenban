import { element } from "../../grants/view/dom.ts";
import type { Metric, Period } from "../../parent-overview/contracts.ts";
import { chartMarks } from "../../parent-trends/chart.ts";
import { metricLabels } from "../../parent-trends/contracts.ts";
import { daysInRange, type Granularity } from "../../parent-trends/dates.ts";
import {
  number,
  periodText,
  scoreText,
  updateText,
  valueText,
} from "../../parent-trends/format.ts";
import {
  capabilityCountsText,
  capabilityKey,
  capabilityLabels,
  capabilitySourceText,
  type CapabilitySeries,
} from "./capabilities.ts";
import { trainingMetricKeys, type OrganizationMetrics } from "./contracts.ts";

const granularityNames = { day: "按日", week: "按周", month: "按月" } as const;
const scientific = new Intl.NumberFormat("zh-CN", {
  notation: "scientific",
  maximumFractionDigits: 2,
});
const noCapabilityData = "该周期暂无可用的签发报告能力数据。";

type Detail = readonly [heading: string, ...facts: string[]];

interface Axis {
  readonly min: number;
  readonly max: number;
  readonly divisor: number;
  readonly label: string;
}

interface PlotMark {
  readonly x: number;
  readonly y: number;
  readonly startsSegment: boolean;
  readonly detail: Detail;
}

interface ChartPlot {
  readonly period: Pick<Period, "start" | "end">;
  readonly granularity: Granularity;
  readonly columns: number;
  readonly axis: Axis;
  readonly marks: readonly PlotMark[];
  readonly empty: string;
  readonly summary: Detail;
}

interface ChartChoice {
  readonly metric: (typeof trainingMetricKeys)[number] | CapabilitySeries["metric"];
  readonly label: string;
  readonly source?: string;
  readonly plot: () => ChartPlot | null;
}

function trainingAxis(metrics: readonly Metric[], unit: Metric["unit"]): Axis {
  if (unit === "percent") return { min: 0, max: 100, divisor: 1, label: "%" };
  const largest = metrics.reduce((max, metric) => Math.max(max, metric.value ?? 0), 1);
  if (largest < 1_000) return { min: 0, max: largest, divisor: 1, label: "毫秒" };
  return largest < 60_000
    ? { min: 0, max: Math.ceil(largest / 1_000) * 1_000, divisor: 1_000, label: "秒" }
    : { min: 0, max: Math.ceil(largest / 60_000) * 60_000, divisor: 60_000, label: "分钟" };
}

function trainingDetails(metric: Metric): Detail {
  const { numerator, denominator, sampleCount, calculationVersion, period } = metric;
  const counts = [`样本量 ${number.format(sampleCount)}`];
  if (numerator !== null) counts.push(`分子 ${number.format(numerator)}`);
  counts.push(denominator === null ? "分母不适用" : `分母 ${number.format(denominator)}`);
  return [
    metric.value === null ? periodText(period) : `${periodText(period)} · ${valueText(metric)}`,
    counts.join(" · "),
    [calculationVersion && `统计版本 ${calculationVersion}`, updateText(metric)]
      .filter(Boolean)
      .join(" · "),
  ];
}

function trainingPlot(data: OrganizationMetrics, aggregate: Metric): ChartPlot {
  const metrics = data.series.flatMap(({ metrics }) =>
    metrics.filter(({ key }) => key === aggregate.key),
  );
  const axis = trainingAxis(metrics, aggregate.unit);
  return {
    period: {
      start: metrics[0]?.period.start ?? data.period.start,
      end: metrics.at(-1)?.period.end ?? data.period.end,
    },
    granularity: data.granularity,
    columns: metrics.length,
    axis,
    marks: chartMarks(metrics, axis.max).map(({ metric, x, y, startsSegment }) => ({
      x,
      y,
      startsSegment,
      detail: trainingDetails(metric),
    })),
    empty: aggregate.value === null ? valueText(aggregate) : "该周期暂无趋势数据",
    summary: trainingDetails(aggregate),
  };
}

function capabilityPlot(data: OrganizationMetrics, series: CapabilitySeries): ChartPlot {
  const { period, granularity } = data;
  const { summary, points } = series;
  let min = 0;
  let max = 0;
  for (const point of points) {
    min = Math.min(min, point.value);
    max = Math.max(max, point.value);
  }
  if (min === max) max = 1;
  const ratio = Number.isFinite(max - min) ? 1 : 0.5;
  const bottom = min * ratio;
  const span = max * ratio - bottom;
  const days = daysInRange(period.start, period.end);
  const marks = points.map<PlotMark>((point, index) => {
    const previous = points[index - 1];
    const offset = daysInRange(period.start, point.start) - 1;
    const midpoint = offset + (daysInRange(point.start, point.end) - 1) / 2;
    return {
      x: days === 1 ? 0.5 : 0.06 + (0.88 * midpoint) / (days - 1),
      y: 0.14 + 0.72 * (1 - (point.value * ratio - bottom) / span),
      startsSegment: !previous || daysInRange(previous.end, point.start) !== 2,
      detail: [`${periodText(point)} · ${scoreText(point.value)}`, capabilityCountsText(point)],
    };
  });
  return {
    period,
    granularity,
    columns: data.series.length,
    axis: { min, max, divisor: 1, label: "分" },
    marks,
    empty: "该周期暂无可绘制的能力数据。",
    summary: [`周期汇总 ${scoreText(summary.value)}`, capabilityCountsText(summary)],
  };
}

function detailElements([heading, ...facts]: Detail): HTMLElement[] {
  return [
    element("strong", "", heading),
    ...facts.map((fact) => element("p", "plan-caption", fact)),
  ];
}

function controls(label: string): HTMLDivElement {
  const group = element("div", "collaboration-chart-controls");
  group.setAttribute("role", "group");
  group.setAttribute("aria-label", label);
  return group;
}

export class OverviewChart {
  private observer: ResizeObserver | null = null;
  private selected: string | undefined;

  constructor(private readonly host: HTMLElement) {}

  clear(): void {
    this.stopObserving();
    if (!trainingMetricKeys.some((key) => key === this.selected)) this.selected = undefined;
    this.host.replaceChildren();
  }

  show(data: OrganizationMetrics, otherPeriod: readonly CapabilitySeries[] = []): void {
    this.stopObserving();
    const area = element("div", "collaboration-chart-area");
    const training = controls("训练趋势指标");
    const capabilities = controls("能力趋势分项");
    const choices = new Map<string, { button: HTMLButtonElement; choice: ChartChoice }>();
    const select = (id: string): void => {
      const selected = choices.get(id);
      if (!selected) return;
      for (const [key, { button }] of choices) {
        button.setAttribute("aria-pressed", String(key === id));
      }
      this.showPlot(area, selected.choice);
    };
    const addChoice = (group: HTMLElement, id: string, choice: ChartChoice): void => {
      const button = element("button", "plan-button");
      button.type = "button";
      button.setAttribute("aria-pressed", "false");
      const label = element("span", "", choice.label);
      if (choice.source)
        label.append(element("small", "collaboration-chart-source", choice.source));
      button.append(label);
      button.addEventListener("click", () => {
        this.selected = id;
        select(id);
      });
      group.append(button);
      choices.set(id, { button, choice });
    };

    for (const key of trainingMetricKeys) {
      const aggregate = data.metrics.find((metric) => metric.key === key);
      if (!aggregate) continue;
      addChoice(training, key, {
        metric: key,
        label: metricLabels[key],
        plot: () => trainingPlot(data, aggregate),
      });
    }

    const series = data.capabilitySeries ?? [];
    const observed = new Map(series.map((item) => [capabilityKey(item), item]));
    const available = new Map(observed);
    for (const item of otherPeriod) {
      const key = capabilityKey(item);
      if (!available.has(key)) available.set(key, item);
    }
    for (const [id, item] of available) {
      addChoice(capabilities, id, {
        metric: item.metric,
        label: capabilityLabels[item.metric],
        source: capabilitySourceText(item),
        plot: () => {
          const candidate = observed.get(id);
          return candidate ? capabilityPlot(data, candidate) : null;
        },
      });
    }
    this.host.replaceChildren(
      training,
      ...(available.size
        ? [element("p", "plan-caption", "按核验通过的签发报告等权平均"), capabilities]
        : [element("p", "plan-caption", noCapabilityData)]),
      area,
    );
    const preferred = series[0];
    const measured = trainingMetricKeys.find((key) =>
      data.series.some(({ metrics }) =>
        metrics.some((item) => item.key === key && item.value !== null),
      ),
    );
    const first = measured ?? (preferred ? capabilityKey(preferred) : "trainingCompletionRate");
    select(this.selected && choices.has(this.selected) ? this.selected : first);
  }

  private stopObserving(): void {
    this.observer?.disconnect();
    this.observer = null;
  }

  private showPlot(area: HTMLElement, choice: ChartChoice): void {
    this.stopObserving();
    const plot = choice.plot();
    if (!plot) {
      area.replaceChildren(element("p", "plan-empty", "该周期暂无同口径能力数据。"));
      return;
    }

    const { axis, marks } = plot;
    const detail = element("div", "collaboration-point-detail");
    detail.id = "overview-point-detail";
    detail.setAttribute("aria-live", "polite");
    if (marks.length === 0) {
      detail.append(...detailElements(plot.summary));
      area.replaceChildren(element("p", "plan-empty", plot.empty), detail);
      return;
    }

    const viewport = element("div", "collaboration-chart-scroll");
    const frame = element("div", "collaboration-chart-frame");
    frame.style.minWidth = `${Math.max(0, plot.columns - 1) * 32 + 80}px`;
    const track = element("div", "collaboration-plot");
    track.dataset.metric = choice.metric;
    track.setAttribute("role", "group");
    track.setAttribute("aria-label", `${choice.label}数据点`);
    const scaleLabels = element("div", "collaboration-scale");
    scaleLabels.setAttribute("aria-hidden", "true");
    for (const fraction of [1, 0.5, 0]) {
      const top = `${14 + 72 * (1 - fraction)}%`;
      const gridline = element("div", "collaboration-gridline");
      gridline.style.top = top;
      gridline.setAttribute("aria-hidden", "true");
      track.append(gridline);
      const tickValue = (axis.max * fraction + axis.min * (1 - fraction)) / axis.divisor;
      const magnitude = Math.abs(tickValue);
      const formatter =
        magnitude >= 10_000_000 || (magnitude > 0 && magnitude < 0.01) ? scientific : number;
      const tick = element("span", "", formatter.format(tickValue));
      tick.style.top = top;
      scaleLabels.append(tick);
    }
    const canvas = element("canvas", "collaboration-lines");
    canvas.setAttribute("aria-hidden", "true");
    track.append(canvas);

    const buttons: HTMLButtonElement[] = [];
    const activate = (button: HTMLButtonElement, point: Detail): void => {
      for (const candidate of buttons)
        candidate.setAttribute("aria-pressed", String(candidate === button));
      detail.replaceChildren(...detailElements(point));
    };
    for (const { detail: point, x, y } of marks) {
      const button = element("button", "collaboration-point");
      button.type = "button";
      button.style.left = `${x * 100}%`;
      button.style.top = `${y * 100}%`;
      button.setAttribute("aria-label", `${choice.label}，${point[0]}`);
      button.setAttribute("aria-controls", detail.id);
      button.setAttribute("aria-pressed", "false");
      button.addEventListener("click", () => activate(button, point));
      track.append(button);
      buttons.push(button);
    }
    const dates = element("div", "collaboration-chart-dates");
    dates.setAttribute("aria-hidden", "true");
    const { start, end } = plot.period;
    dates.append(element("span", "", start.slice(5)));
    if (end !== start) dates.append(element("span", "", end.slice(5)));
    frame.append(scaleLabels, track, dates);
    viewport.append(frame);
    const caption = `${granularityNames[plot.granularity]} · 单位 ${axis.label}`;
    area.replaceChildren(element("p", "plan-caption", caption), viewport, detail);
    if (choice.source) {
      const summary = element("div", "collaboration-capability-summary");
      summary.append(...detailElements(plot.summary));
      area.prepend(summary);
    }
    const latest = marks.at(-1);
    const lastButton = buttons.at(-1);
    if (latest && lastButton) activate(lastButton, latest.detail);

    const paint = (): void => paintTrend(track, canvas, marks);
    paint();
    this.observer = new ResizeObserver(paint);
    this.observer.observe(track);
  }
}

function paintTrend(
  track: HTMLElement,
  canvas: HTMLCanvasElement,
  marks: readonly PlotMark[],
): void {
  const { width, height } = track.getBoundingClientRect();
  if (!width || !height) return;
  const ratio = Math.min(window.devicePixelRatio || 1, 3, 16_384 / width, 16_384 / height);
  canvas.width = Math.round(width * ratio);
  canvas.height = Math.round(height * ratio);
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  ctx.scale(ratio, ratio);
  ctx.strokeStyle = getComputedStyle(track).getPropertyValue("--collaboration-chart-color").trim();
  ctx.lineWidth = 2;
  ctx.lineJoin = "round";
  ctx.beginPath();
  for (const { x, y, startsSegment } of marks) {
    if (startsSegment) ctx.moveTo(x * width, y * height);
    else ctx.lineTo(x * width, y * height);
  }
  ctx.stroke();
}
