import { element } from "../../grants/view/dom.ts";
import type { Metric, MetricKey } from "../../parent-overview/contracts.ts";
import { chartMarks } from "../../parent-trends/chart.ts";
import { metricKeys, metricLabels } from "../../parent-trends/contracts.ts";
import { number, periodText, updateText, valueText } from "../../parent-trends/format.ts";
import type { OrganizationMetrics } from "./contracts.ts";

const granularityNames = { day: "按日", week: "按周", month: "按月" } as const;

function axis(metrics: readonly Metric[], unit: Metric["unit"]) {
  if (unit === "percent") return { max: 100, divisor: 1, label: "%" };
  const largest = metrics.reduce((max, metric) => Math.max(max, metric.value ?? 0), 1);
  if (unit === "score") return { max: Math.ceil(largest), divisor: 1, label: "分" };
  if (largest < 1_000) return { max: largest, divisor: 1, label: "毫秒" };
  return largest < 60_000
    ? { max: Math.ceil(largest / 1_000) * 1_000, divisor: 1_000, label: "秒" }
    : { max: Math.ceil(largest / 60_000) * 60_000, divisor: 60_000, label: "分钟" };
}

function details(metric: Metric, showValue = true): HTMLElement[] {
  const { numerator, denominator, sampleCount, calculationVersion, period } = metric;
  const counts = [`样本量 ${number.format(sampleCount)}`];
  if (numerator !== null) counts.push(`分子 ${number.format(numerator)}`);
  counts.push(denominator === null ? "分母不适用" : `分母 ${number.format(denominator)}`);
  return [
    element(
      "strong",
      "",
      showValue ? `${periodText(period)} · ${valueText(metric)}` : periodText(period),
    ),
    element("p", "plan-caption", counts.join(" · ")),
    element(
      "p",
      "plan-caption",
      [calculationVersion && `统计版本 ${calculationVersion}`, updateText(metric)]
        .filter(Boolean)
        .join(" · "),
    ),
  ];
}

export class OverviewChart {
  private observer: ResizeObserver | null = null;
  private selected: MetricKey | undefined;

  constructor(private readonly host: HTMLElement) {}

  clear(): void {
    this.observer?.disconnect();
    this.observer = null;
    this.host.replaceChildren();
  }

  show(data: OrganizationMetrics): void {
    this.clear();
    const choices = element("div", "collaboration-chart-controls");
    choices.setAttribute("role", "group");
    choices.setAttribute("aria-label", "趋势指标");
    const area = element("div", "collaboration-chart-area");
    const buttons = new Map<MetricKey, HTMLButtonElement>();
    const select = (key: MetricKey): void => {
      for (const [candidate, button] of buttons) {
        button.setAttribute("aria-pressed", String(candidate === key));
      }
      const metric = data.metrics.find((item) => item.key === key);
      if (metric) this.plot(area, data, metric);
    };
    for (const key of metricKeys) {
      const button = element("button", "plan-button", metricLabels[key]);
      button.type = "button";
      button.addEventListener("click", () => {
        this.selected = key;
        select(key);
      });
      choices.append(button);
      buttons.set(key, button);
    }
    this.host.append(choices, area);
    const measured = metricKeys.find((key) =>
      data.series.some(({ metrics }) =>
        metrics.some((metric) => metric.key === key && metric.value !== null),
      ),
    );
    select(this.selected ?? measured ?? "trainingCompletionRate");
  }

  private plot(area: HTMLElement, data: OrganizationMetrics, aggregate: Metric): void {
    this.observer?.disconnect();
    this.observer = null;
    const { key, unit } = aggregate;
    const metrics = data.series.flatMap(({ metrics: bucket }) =>
      bucket.filter((metric) => metric.key === key),
    );
    const scale = axis(metrics, unit);
    const marks = chartMarks(metrics, scale.max);
    const detail = element("div", "collaboration-point-detail");
    detail.id = "overview-point-detail";
    detail.setAttribute("aria-live", "polite");
    if (marks.length === 0) {
      const empty = aggregate.value === null ? valueText(aggregate) : "该周期暂无趋势数据";
      detail.append(...details(aggregate, aggregate.value !== null));
      area.replaceChildren(element("p", "plan-empty", empty), detail);
      return;
    }

    const viewport = element("div", "collaboration-chart-scroll");
    const frame = element("div", "collaboration-chart-frame");
    frame.style.minWidth = `${Math.max(0, metrics.length - 1) * 32 + 80}px`;
    const plot = element("div", "collaboration-plot");
    plot.dataset.metric = key;
    plot.setAttribute("role", "group");
    plot.setAttribute("aria-label", `${metricLabels[key]}数据点`);
    const scaleLabels = element("div", "collaboration-scale");
    scaleLabels.setAttribute("aria-hidden", "true");
    for (const fraction of [1, 0.5, 0]) {
      const top = `${14 + 72 * (1 - fraction)}%`;
      const gridline = element("div", "collaboration-gridline");
      gridline.style.top = top;
      gridline.setAttribute("aria-hidden", "true");
      plot.append(gridline);
      const tick = element("span", "", number.format((scale.max * fraction) / scale.divisor));
      tick.style.top = top;
      scaleLabels.append(tick);
    }
    const canvas = element("canvas", "collaboration-lines");
    canvas.setAttribute("aria-hidden", "true");
    plot.append(canvas);

    const buttons: HTMLButtonElement[] = [];
    const activate = (button: HTMLButtonElement, metric: Metric): void => {
      for (const point of buttons) point.setAttribute("aria-pressed", String(point === button));
      detail.replaceChildren(...details(metric));
    };
    for (const { metric, x, y } of marks) {
      const point = element("button", "collaboration-point");
      point.type = "button";
      point.style.left = `${x * 100}%`;
      point.style.top = `${y * 100}%`;
      const label = `${metricLabels[key]}，${periodText(metric.period)}，${valueText(metric)}`;
      point.setAttribute("aria-label", label);
      point.setAttribute("aria-controls", detail.id);
      point.setAttribute("aria-pressed", "false");
      point.addEventListener("click", () => activate(point, metric));
      plot.append(point);
      buttons.push(point);
    }
    const dates = element("div", "collaboration-chart-dates");
    dates.setAttribute("aria-hidden", "true");
    const first = metrics[0]?.period.start;
    const last = metrics.at(-1)?.period.end;
    if (first) dates.append(element("span", "", first.slice(5)));
    if (last && last !== first) dates.append(element("span", "", last.slice(5)));
    frame.append(scaleLabels, plot, dates);
    viewport.append(frame);
    const caption = `${granularityNames[data.granularity]} · 单位 ${scale.label}`;
    area.replaceChildren(element("p", "plan-caption", caption), viewport, detail);
    const latest = marks.at(-1);
    const lastButton = buttons.at(-1);
    if (latest && lastButton) activate(lastButton, latest.metric);

    const paint = (): void => {
      const { width, height } = plot.getBoundingClientRect();
      if (!width || !height) return;
      const ratio = Math.min(window.devicePixelRatio || 1, 3, 16_384 / width, 16_384 / height);
      canvas.width = Math.round(width * ratio);
      canvas.height = Math.round(height * ratio);
      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      ctx.scale(ratio, ratio);
      ctx.strokeStyle = getComputedStyle(plot)
        .getPropertyValue("--collaboration-chart-color")
        .trim();
      ctx.lineWidth = 2;
      ctx.lineJoin = "round";
      ctx.beginPath();
      for (const { x, y, startsSegment } of marks) {
        if (startsSegment) ctx.moveTo(x * width, y * height);
        else ctx.lineTo(x * width, y * height);
      }
      ctx.stroke();
    };
    paint();
    this.observer = new ResizeObserver(paint);
    this.observer.observe(plot);
  }
}
