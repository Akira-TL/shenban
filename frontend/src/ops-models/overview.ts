import "./overview.css";
import { isObject, isRevision } from "../grants/api/primitives.ts";
import { metricSections } from "../ops-monitoring/metrics.ts";
import { qualitySummary, qualityTrend, readQuality, resourceUsage } from "./observations.ts";
import {
  element,
  icon,
  labelled,
  link,
  live,
  message,
  mount,
  pathFor,
  request,
  row,
  type Context,
  type Page,
} from "./workspace.ts";

const day = 86_400_000;
const numbers = new Intl.NumberFormat("zh-CN");
const counts = [
  ["onlineModelCount", "在线模型版本", "models"],
  ["trainingRunCount", "训练任务", "training"],
  ["eligibleSampleCount", "可用样本", "datasets"],
  ["requestCount", "近 24 小时调用量", "logs"],
] as const;

function panel(title: string): HTMLElement {
  const section = element("section", "", "dashboard-panel");
  section.append(element("h2", title));
  return section;
}

function empty(text: string, symbol: string): HTMLElement {
  const note = element("div", "", "dashboard-empty");
  note.append(icon(symbol), element("span", text));
  return note;
}

function shortcut(
  label: string,
  target: Page,
  destination?: (page: Page) => string,
): HTMLAnchorElement {
  if (destination) {
    const item = link(label, destination(target));
    item.append(icon("caret-right"));
    return item;
  }
  const item = element("a", label, "plan-button");
  item.setAttribute("role", "link");
  item.setAttribute("aria-disabled", "true");
  item.append(icon("caret-right"));
  return item;
}

function metricCards(overview: object | null, destination?: (page: Page) => string): HTMLElement {
  const grid = element("section", "", "dashboard-metric-grid");
  grid.setAttribute("aria-label", "运行指标");
  for (const [field, label, target] of counts) {
    const card = element("article", "", "dashboard-metric");
    const value = isObject(overview) ? overview[field] : null;
    const amount = element(
      "p",
      isRevision(value) ? numbers.format(value) : "暂无数据",
      "dashboard-metric-value",
    );
    amount.toggleAttribute("data-empty", !isRevision(value));
    const details = shortcut("查看详情", target, destination);
    details.className = "dashboard-metric-link";
    details.setAttribute("aria-label", `查看${label}详情`);
    card.append(element("h2", label), amount, details);
    grid.append(card);
  }
  return grid;
}

function deploymentOverview(overview: object | null): HTMLElement {
  const deployments = isObject(overview) ? overview.deploymentInstanceCount : null;
  const versions = isObject(overview) ? overview.onlineModelCount : null;
  if (!isRevision(deployments) && !isRevision(versions))
    return empty("暂无可核对的模型运行数据", "stack");

  const summary = element("dl", "", "ops-deployment-counts");
  for (const [label, value] of [
    ["在线模型版本", versions],
    ["部署实例", deployments],
  ] as const) {
    const observation = element("div");
    observation.append(
      element("dt", label),
      element("dd", isRevision(value) ? numbers.format(value) : "暂无数据"),
    );
    summary.append(observation);
  }
  return summary;
}

function render(
  root: HTMLElement,
  destination?: (page: Page) => string,
  recent?: object,
  history?: object,
): void {
  const overview = isObject(recent) && isObject(recent.overview) ? recent.overview : null;
  const grid = element("div", "", "dashboard-panel-grid ops-summary-panels");
  const quality = panel("识别质量");
  const latest = readQuality(recent).at(-1);
  quality.append(
    latest ? qualitySummary(latest) : empty("暂无可核对的识别质量评测", "crosshair"),
    shortcut("进入质量监控", "monitoring", destination),
  );
  const trend = panel("近 30 天字符错误率趋势");
  trend.append(
    qualityTrend(readQuality(history)) ?? empty("当前范围暂无足够的同口径评测", "chart-line"),
  );
  const deployments = panel("模型运行状态");
  deployments.append(deploymentOverview(overview), shortcut("查看模型版本", "models", destination));
  const usage = panel("资源使用");
  usage.append(resourceUsage(recent), shortcut("查看任务", "training", destination));
  grid.append(quality, trend, deployments, usage);
  root.replaceChildren(metricCards(overview, destination), grid);
}

async function observations(
  context: Context,
  environment: string,
  end: Date,
  days: number,
  granularity: "hour" | "day",
): Promise<object | undefined> {
  const query = new URLSearchParams({
    environment,
    start: new Date(end.getTime() - day * days).toISOString(),
    end: end.toISOString(),
    granularity,
  });
  const { data } = await request(context, `/ops/metrics?${query}`);
  return isObject(data) && data.status === "available" ? data : undefined;
}

function page(context: Context): void {
  const form = element("form", "", "ops-overview-filter");
  form.noValidate = true;
  const environment = element("input");
  environment.placeholder = "已授权的环境标识";
  environment.maxLength = 40;
  environment.required = true;
  const loadButton = element("button", "读取运行数据", "plan-button plan-primary");
  loadButton.type = "submit";
  const notice = live("选择环境后读取运行数据。");
  const dashboard = element("div", "", "ops-overview");
  const destination = (target: Page) => pathFor(target, context.orgId);
  let reading: AbortController | null = null;

  async function load(): Promise<void> {
    const selected = environment.value.trim();
    reading?.abort();
    render(dashboard, destination);
    if (!/^[a-z][a-z0-9_-]{0,39}$/.test(selected)) {
      notice.textContent = "请输入有效的环境标识。";
      environment.focus();
      return;
    }
    reading = new AbortController();
    const signal = AbortSignal.any([context.signal, reading.signal]);
    const query = { ...context, signal };
    notice.textContent = "正在读取已授权环境的运行数据…";
    const end = new Date();
    const [recent, history] = await Promise.allSettled([
      observations(query, selected, end, 1, "hour"),
      observations(query, selected, end, 30, "day"),
    ]);
    if (signal.aborted) return;
    for (const result of [recent, history]) {
      if (result.status === "rejected" && context.recover(result.reason)) return;
    }
    const latest = recent.status === "fulfilled" ? recent.value : undefined;
    const trend = history.status === "fulfilled" ? history.value : undefined;
    render(dashboard, destination, latest, trend);
    if (latest) {
      const details = element("details", "", "ops-observation-details");
      const sections = element("div", "", "ops-grid");
      sections.append(...metricSections(latest));
      details.append(element("summary", "查看近 24 小时监控明细"), sections);
      dashboard.append(details);
    }
    if (recent.status === "rejected") notice.textContent = message(recent.reason);
    else if (!latest) notice.textContent = "当前环境的运行指标暂时无法核验。";
    else if (!trend) notice.textContent = "近 30 天的运行观测暂未获取。";
    else notice.textContent = "";
  }

  form.append(row(labelled("运行环境", environment), loadButton), notice);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    void load();
  });
  environment.addEventListener("input", () => {
    reading?.abort();
    notice.textContent = "选择环境后读取运行数据。";
    render(dashboard, destination);
  });
  render(dashboard, destination);
  context.root.replaceChildren(form, dashboard);
}

export function mountOverview(): void {
  mount("overview", "ops.monitoring.read", page, (root) => {
    const dashboard = element("div", "", "ops-overview");
    render(dashboard);
    root.append(dashboard);
  });
}

function sampleObservation(start: number, end: number, errors: number) {
  return {
    start: new Date(start).toISOString(),
    end: new Date(end).toISOString(),
    quality: {
      modelVersionId: "de000001-0000-4000-8000-000000000012",
      datasetVersionId: "de000002-0000-4000-8000-000000000002",
      cohortRef: "de000003-0000-4000-8000-000000000001",
      normalizationVersion: "zh-demo-v1",
      errors,
      referenceCharacters: 2500,
      sampleCount: 120,
    },
  };
}

export function renderSampleOverview(root: HTMLElement): void {
  const end = Date.UTC(2026, 11, 4, 12);
  const windowLength = 5 * day;
  const history = {
    metrics: [310, 290, 270, 245, 225, 210].map((errors, index, counts) => {
      const bound = end - (counts.length - 1 - index) * windowLength;
      return sampleObservation(bound - windowLength, bound, errors);
    }),
  };
  const recent = {
    overview: {
      onlineModelCount: 2,
      trainingRunCount: 3,
      eligibleSampleCount: 1280,
      requestCount: 8640,
      deploymentInstanceCount: 3,
    },
    metrics: [sampleObservation(end - day, end, 210)],
    resourceUsage: [
      { resource: "gpu", percent: 64 },
      { resource: "cpu", percent: 37 },
      { resource: "storage", percent: 52 },
    ].map((item) => ({ ...item, measuredAt: new Date(end).toISOString(), sampleCount: 24 })),
  };
  const dashboard = element("div", "", "ops-overview");
  render(dashboard, pathFor, recent, history);
  root.append(element("p", "统计截至 2026-12-04", "ops-note"), dashboard);
}
