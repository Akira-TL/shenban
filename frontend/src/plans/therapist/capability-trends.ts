import {
  isList,
  isObject,
  isPositiveInteger,
  isUuid,
  sameId,
} from "../../grants/api/primitives.ts";
import { element } from "../../grants/view/dom.ts";
import { therapistReportsPath } from "../../therapist-assessments/report-link.ts";
import { PlanError, request } from "../api.ts";
import { isDay } from "../contracts.ts";
import "./capability-trends.css";

const metricNames = {
  pronunciationClarity: "发音清晰度",
  wordExpression: "词语表达",
  sentenceExpression: "句子表达",
} as const;
const periodNames = { "30d": "近 30 天", "90d": "近 90 天" } as const;

type Metric = keyof typeof metricNames;
type PeriodChoice = keyof typeof periodNames;

interface Interval {
  readonly start: string;
  readonly end: string;
}

interface Period extends Interval {
  readonly timezone: string;
}

interface Point extends Interval {
  readonly value: number;
  readonly sampleCount: number;
  readonly reportCount: number;
  readonly childCount: number;
  readonly reportVersionId: string | null;
}

interface Series {
  readonly metric: Metric;
  readonly scaleVersionId: string;
  readonly scaleVersion: number;
  readonly scaleTitle: string;
  readonly aggregation: "mean" | "sum";
  readonly points: readonly Point[];
}

interface Trends {
  readonly orgId: string;
  readonly childId: string | null;
  readonly period: Period;
  readonly series: readonly Series[];
}

interface Mark {
  readonly point: Point;
  readonly x: number;
  readonly y: number;
  readonly joined: boolean;
}

type OpenPoint = (series: Series, point: Point, trigger: HTMLButtonElement) => void;

const dayMs = 86_400_000;
const scoreNumber = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 3 });
const mounts = new WeakMap<HTMLElement, AbortController>();

function isInterval(value: unknown): value is Interval {
  return isObject(value) && isDay(value.start) && isDay(value.end) && value.start <= value.end;
}

function isPeriod(value: unknown): value is Period {
  return (
    isObject(value) &&
    typeof value.timezone === "string" &&
    value.timezone.trim().length > 0 &&
    isInterval(value)
  );
}

function isPoint(value: unknown): value is Point {
  return (
    isObject(value) &&
    typeof value.value === "number" &&
    Number.isFinite(value.value) &&
    isPositiveInteger(value.sampleCount) &&
    isPositiveInteger(value.reportCount) &&
    isPositiveInteger(value.childCount) &&
    (value.reportVersionId === null || isUuid(value.reportVersionId)) &&
    isInterval(value)
  );
}

function isSeries(value: unknown): value is Series {
  return (
    isObject(value) &&
    typeof value.metric === "string" &&
    Object.hasOwn(metricNames, value.metric) &&
    isUuid(value.scaleVersionId) &&
    isPositiveInteger(value.scaleVersion) &&
    typeof value.scaleTitle === "string" &&
    value.scaleTitle.trim().length > 0 &&
    (value.aggregation === "mean" || value.aggregation === "sum") &&
    isList(value.points, isPoint)
  );
}

function requireTrends(
  reply: unknown,
  orgId: string,
  childId: string | null,
  days: PeriodChoice,
): Trends {
  if (
    !isObject(reply) ||
    !isUuid(reply.orgId) ||
    !sameId(reply.orgId, orgId) ||
    (childId === null
      ? reply.childId !== null
      : !isUuid(reply.childId) || !sameId(reply.childId, childId)) ||
    !isPeriod(reply.period) ||
    !isList(reply.series, isSeries)
  ) {
    throw new PlanError("能力趋势回执与当前机构或儿童不一致。");
  }

  const period = reply.period;
  const keys = reply.series.map(
    ({ metric, scaleVersionId }) => `${metric}/${scaleVersionId.toLowerCase()}`,
  );
  if (new Set(keys).size !== keys.length) throw new PlanError("量表版本与能力分项重复。");
  if (Date.parse(period.end) - Date.parse(period.start) !== (days === "30d" ? 29 : 89) * dayMs)
    throw new PlanError("能力趋势回执的日期范围不一致。");
  const series = reply.series.map((item) => {
    const points = [...item.points].sort((left, right) => left.start.localeCompare(right.start));
    let previous: Point | undefined;
    for (const point of points) {
      if (
        point.start < period.start ||
        point.end > period.end ||
        point.sampleCount < point.reportCount ||
        point.reportCount < point.childCount ||
        (childId !== null && point.childCount !== 1) ||
        (point.reportVersionId !== null && (childId === null || point.reportCount !== 1)) ||
        (previous && point.start <= previous.end)
      ) {
        throw new PlanError("能力趋势中的周次或统计范围无法核对。");
      }
      previous = point;
    }
    return { ...item, points };
  });
  return { orgId, childId, period, series };
}

function dateText({ start, end }: Interval): string {
  return start === end ? start : `${start} 至 ${end}`;
}

function scaleText(series: Series): string {
  return `${series.scaleTitle} · 第 ${series.scaleVersion} 版`;
}

function scoreMethod(series: Series): string {
  return series.aggregation === "mean" ? "单份评估按量表取平均" : "单份评估按量表求和";
}

function button(label: string, className = "plan-button"): HTMLButtonElement {
  const control = element("button", className, label);
  control.type = "button";
  return control;
}

function makePointDialog(
  orgId: string,
  childId: string | null,
  signal: AbortSignal,
): { dialog: HTMLDialogElement; open: OpenPoint } {
  const dialog = element("dialog", "plan-dialog capability-trends-dialog");
  const title = element("h2");
  const list = element("dl", "capability-trends-facts");
  const form = element("form", "plan-dialog-form");
  form.method = "dialog";
  const close = element("button", "plan-button plan-primary", "关闭详情");
  close.type = "submit";
  close.autofocus = true;
  const report = element("a", "plan-button", "查看签发报告");
  report.hidden = true;
  form.append(title, list, report, close);
  dialog.append(form);

  let trigger: HTMLButtonElement | null = null;
  dialog.addEventListener("close", () => {
    if (dialog.open) return;
    if (!signal.aborted && trigger?.isConnected) trigger.focus({ preventScroll: true });
    list.replaceChildren();
    report.hidden = true;
    report.removeAttribute("href");
    trigger = null;
  });

  return {
    dialog,
    open(series, point, opener) {
      if (signal.aborted || dialog.open) return;
      trigger = opener;
      const heading = `${metricNames[series.metric]}点位详情`;
      title.textContent = heading;
      dialog.setAttribute("aria-label", heading);
      const facts = [
        ["量表版本", scaleText(series)],
        ["周次", dateText(point)],
        ["分值", `${scoreNumber.format(point.value)} 分`],
        ["计分口径", `${scoreMethod(series)}，周点取报告分值的平均。`],
        ["样本数", String(point.sampleCount)],
        ["签发报告数", String(point.reportCount)],
        ["儿童数", String(point.childCount)],
      ];
      if (childId && point.reportVersionId) {
        facts.push(["签发报告版本", point.reportVersionId]);
        report.href = therapistReportsPath(orgId, childId, point.reportVersionId);
        report.hidden = false;
      }
      list.replaceChildren(
        ...facts.flatMap(([label, value]) => [element("dt", "", label), element("dd", "", value)]),
      );
      dialog.showModal();
    },
  };
}

function drawLines(marks: readonly Mark[]): HTMLCanvasElement {
  const canvas = element("canvas", "capability-trends-lines");
  canvas.width = 1200;
  canvas.height = 400;
  canvas.setAttribute("aria-hidden", "true");
  const context = canvas.getContext("2d");
  if (!context) return canvas;
  context.strokeStyle = "#315bb5";
  context.lineWidth = 4;
  context.lineCap = "round";
  context.lineJoin = "round";
  context.beginPath();
  for (const { x, y, joined } of marks) {
    if (joined) context.lineTo(x * canvas.width, y * canvas.height);
    else context.moveTo(x * canvas.width, y * canvas.height);
  }
  context.stroke();
  return canvas;
}

function plot(period: Period, series: Series, open: OpenPoint, signal: AbortSignal): HTMLElement {
  const values = series.points.map(({ value }) => value);
  const low = Math.min(...values);
  const high = Math.max(...values);
  const halfway = low / 2 + high / 2;
  const span = high - low;
  const heightAt = (value: number) => {
    if (!span) return 0.5;
    const fraction = Number.isFinite(span)
      ? (value - low) / span
      : (value / 2 - low / 2) / (high / 2 - low / 2);
    return 0.88 - 0.76 * fraction;
  };
  const min = Date.parse(period.start);
  const max = Date.parse(period.end);

  const area = element("div", "capability-trends-plot");
  area.setAttribute("role", "group");
  area.setAttribute(
    "aria-label",
    `${metricNames[series.metric]}，${scaleText(series)}，周次数据点`,
  );
  const axis = element("div", "capability-trends-axis");
  axis.setAttribute("aria-hidden", "true");
  for (const value of new Set(span ? [high, halfway, low] : [high])) {
    const position = `${heightAt(value) * 100}%`;
    const line = element("span", "capability-trends-gridline");
    line.style.top = position;
    line.setAttribute("aria-hidden", "true");
    area.append(line);
    const tick = element("span", "capability-trends-tick", scoreNumber.format(value));
    tick.style.top = position;
    axis.append(tick);
  }

  const marks = series.points.map((point, index): Mark => {
    const start = Date.parse(point.start);
    const end = Date.parse(point.end);
    const midpoint = start + (end - start) / 2;
    const x = max === min ? 0.5 : 0.06 + (0.88 * (midpoint - min)) / (max - min);
    const previous = series.points[index - 1];
    const joined = Boolean(previous && start === Date.parse(previous.end) + dayMs);
    return { point, x, y: heightAt(point.value), joined };
  });

  area.append(drawLines(marks));
  for (const { point, x, y } of marks) {
    const label = `${metricNames[series.metric]}，${dateText(point)}，${scoreNumber.format(point.value)} 分`;
    const control = button("", "capability-trends-point");
    control.setAttribute("aria-label", label);
    control.setAttribute("aria-haspopup", "dialog");
    control.title = label;
    control.style.left = `${x * 100}%`;
    control.style.top = `${y * 100}%`;
    control.addEventListener("click", () => open(series, point, control), { signal });
    area.append(control);
  }

  const dates = element("div", "capability-trends-dates");
  dates.setAttribute("aria-hidden", "true");
  dates.append(element("span", "", period.start), element("span", "", period.end));

  const frame = element("div", "capability-trends-frame");
  frame.style.minWidth = `${Math.max(300, 64 + Math.ceil((max - min) / (7 * dayMs)) * 38)}px`;
  frame.append(axis, area, dates);
  const scroll = element("div", "capability-trends-scroll");
  scroll.append(frame);
  return scroll;
}

function metricCard(
  metric: Metric,
  data: Trends,
  open: OpenPoint,
  signal: AbortSignal,
): HTMLElement {
  const section = element("section", "capability-trends-metric");
  section.append(element("h3", "", metricNames[metric]));
  const series = data.series.filter((item) => item.metric === metric && item.points.length > 0);
  const first = series[0];
  if (!first) {
    section.append(element("p", "plan-notice", "当前周期没有此分项的签发评估。"));
    return section;
  }

  const selected = element("div", "capability-trends-selection");
  const render = (item: Series): void => {
    selected.replaceChildren(
      element(
        "p",
        "plan-caption",
        `${scaleText(item)} · ${scoreMethod(item)} · 周点取报告分值的平均`,
      ),
      plot(data.period, item, open, signal),
    );
  };
  if (series.length > 1) {
    const control = element("select");
    const labels = series.map(scaleText);
    for (const item of series) {
      const text = scaleText(item);
      const ambiguous = labels.indexOf(text) !== labels.lastIndexOf(text);
      control.append(
        new Option(ambiguous ? `${text} · ${item.scaleVersionId}` : text, item.scaleVersionId),
      );
    }
    const label = element("label", "capability-trends-version", "选择量表版本");
    label.append(control);
    section.append(label);
    control.addEventListener(
      "change",
      () => {
        const picked = series.find((item) => item.scaleVersionId === control.value);
        if (picked) render(picked);
      },
      { signal },
    );
  }
  render(first);
  section.append(selected);
  return section;
}

export function showCapabilityTrends(
  container: HTMLElement,
  orgId: string,
  childId: string | null,
  signal: AbortSignal,
): void {
  if (signal.aborted) return;
  mounts.get(container)?.abort();
  const active = new AbortController();
  mounts.set(container, active);
  const lifetime = AbortSignal.any([signal, active.signal]);
  const panel = element("div", "capability-trends");
  const controls = element("div", "capability-trends-periods");
  controls.setAttribute("role", "group");
  controls.setAttribute("aria-label", "能力趋势统计周期");
  const choices = new Map<PeriodChoice, HTMLButtonElement>();
  for (const period of ["30d", "90d"] as const) {
    const choice = button(periodNames[period]);
    choice.addEventListener("click", () => void load(period), { signal: lifetime });
    controls.append(choice);
    choices.set(period, choice);
  }
  const status = element("p", "plan-notice");
  status.setAttribute("role", "status");
  const retry = button("重新读取能力趋势");
  retry.hidden = true;
  const result = element("div", "capability-trends-result");
  const detail = makePointDialog(orgId, childId, lifetime);
  panel.append(controls, status, retry, result, detail.dialog);
  container.append(panel);

  let selection: PeriodChoice = "30d";
  let loading: AbortController | null = null;
  lifetime.addEventListener(
    "abort",
    () => {
      detail.dialog.close();
      panel.remove();
      if (mounts.get(container) === active) mounts.delete(container);
    },
    { once: true },
  );
  retry.addEventListener("click", () => void load(selection), { signal: lifetime });

  async function load(period: PeriodChoice): Promise<void> {
    if (lifetime.aborted) return;
    selection = period;
    loading?.abort();
    const current = new AbortController();
    loading = current;
    const requestSignal = AbortSignal.any([lifetime, current.signal]);
    for (const [key, choice] of choices)
      choice.setAttribute("aria-pressed", String(key === period));
    detail.dialog.close();
    result.replaceChildren();
    retry.hidden = true;
    status.textContent = "正在读取能力趋势…";
    if (!isUuid(orgId) || (childId !== null && !isUuid(childId))) {
      status.textContent = "无法核对当前机构或儿童的查看范围。";
      return;
    }

    try {
      const query = new URLSearchParams({ period });
      if (childId !== null) query.set("childId", childId);
      const { data } = await request(
        `/organizations/${orgId}/therapist-capability-trends?${query}`,
        orgId,
        requestSignal,
      );
      if (requestSignal.aborted || panel.parentElement !== container) return;
      const trends = requireTrends(data, orgId, childId, period);
      const scope = childId === null ? "当前机构授权范围" : "当前儿童";
      result.append(
        element(
          "p",
          "plan-caption",
          `${scope} · ${dateText(trends.period)} · ${trends.period.timezone}`,
        ),
      );
      if (!trends.series.some(({ points }) => points.length)) {
        status.textContent = "当前周期没有带可用分项的签发评估报告。";
        return;
      }
      const charts = element("div", "capability-trends-charts");
      const metrics = Object.keys(metricNames) as Metric[];
      charts.append(
        ...metrics.map((metric) => metricCard(metric, trends, detail.open, requestSignal)),
      );
      result.append(charts);
      status.textContent = "";
    } catch (error) {
      if (requestSignal.aborted || panel.parentElement !== container) return;
      if (error instanceof PlanError && error.status === 401) {
        status.textContent = "登录会话已失效，请重新登录。";
      } else if (error instanceof PlanError && [403, 404, 410].includes(error.status)) {
        status.textContent = "当前账号没有查看该范围能力趋势的有效授权。";
      } else {
        status.textContent = "能力趋势暂时无法读取，请重试。";
        retry.hidden = false;
      }
    }
  }

  void load(selection);
}
