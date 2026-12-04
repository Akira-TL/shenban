import { element } from "../grants/view/dom.ts";
import type { Period } from "../parent-overview/contracts.ts";
import { updatedText } from "../parent-overview/format.ts";
import { childPath } from "../parent-overview/selection.ts";
import type { ChildChoice } from "../recognition-profile/access.ts";
import { TrendChart } from "./chart.ts";
import type { Comparison, Trends } from "./contracts.ts";
import { previousPeriod, type DateIssue, type Preset, type Range } from "./dates.ts";
import {
  assessmentText,
  deltaText,
  growthText,
  metricLabel,
  periodText,
  sampleText,
  updateText,
  valueText,
} from "./format.ts";

interface Actions {
  readonly select: (childId: string) => void;
  readonly preset: (period: Preset) => void;
  readonly custom: () => void;
  readonly submit: (start: string, end: string) => void;
  readonly cancel: () => void;
  readonly refresh: () => void;
}

function control<T extends HTMLElement>(id: string, kind: new () => T): T {
  const field = document.getElementById(`trends-${id}`);
  if (!(field instanceof kind)) throw new Error(`成长趋势页面缺少控件 ${id}`);
  return field;
}

export function trendsAccountPath(childId: string | null, range: Range | null): string {
  const query = new URLSearchParams();
  if (childId) {
    query.set("childId", childId);
    if (range?.kind === "custom") {
      query.set("start", range.start);
      query.set("end", range.end);
    }
  }
  const next = query.size ? `/parent/trends?${query}` : "/parent/trends";
  return `/account?${new URLSearchParams({ next })}`;
}

function comparisonCard(item: Comparison): HTMLElement {
  const card = element("article", "trends-comparison-metric");
  const label = metricLabel(item.current);
  const source = assessmentText(item.current);
  card.append(element("h3", "", label));
  if (source) card.append(element("p", "trends-muted", source));
  const current = element("p", "trends-comparison-value");
  current.append(
    element("span", "trends-muted", "本期"),
    element("strong", "", valueText(item.current)),
  );
  const baseline = item.baseline ? valueText(item.baseline) : "暂无数据";
  card.append(current, element("p", "trends-muted", `上期 ${baseline}`));
  const delta = deltaText(item);
  if (delta !== null) card.append(element("p", "trends-delta", `差值 ${delta}`));
  card.append(element("p", "trends-muted trends-growth", growthText(item)));
  const details = element("details", "trends-metadata");
  const summary = element("summary", "", "查看口径");
  summary.setAttribute(
    "aria-label",
    source ? `查看${label}的统计口径，${source}` : `查看${label}的统计口径`,
  );
  details.append(
    summary,
    element("p", "", `本期 · ${sampleText(item.current)}`),
    element("p", "", updateText(item.current)),
  );
  if (item.baseline) {
    details.append(
      element("p", "", `上期 · ${sampleText(item.baseline)}`),
      element("p", "", updateText(item.baseline)),
    );
  }
  card.append(details);
  return card;
}

export class TrendsView {
  private readonly directory = control("directory", HTMLLabelElement);
  private readonly child = control("child", HTMLSelectElement);
  private readonly filters = control("filters", HTMLElement);
  private readonly ranges = [...this.filters.querySelectorAll<HTMLButtonElement>("[data-range]")];
  private readonly custom = control("custom", HTMLButtonElement);
  private readonly form = control("date-form", HTMLFormElement);
  private readonly start = control("start", HTMLInputElement);
  private readonly end = control("end", HTMLInputElement);
  private readonly dateError = control("date-error", HTMLParagraphElement);
  private readonly refresh = control("refresh", HTMLButtonElement);
  private readonly feedback = control("feedback", HTMLElement);
  private readonly status = control("notice", HTMLParagraphElement);
  private readonly account = control("account", HTMLAnchorElement);
  private readonly results = control("results", HTMLElement);
  private readonly period = control("period", HTMLParagraphElement);
  private readonly chart = new TrendChart(control("chart", HTMLElement));
  private readonly assessment = control("assessment", HTMLParagraphElement);
  private readonly baseline = control("baseline", HTMLParagraphElement);
  private readonly comparison = control("comparison", HTMLElement);
  private readonly updated = control("updated", HTMLTimeElement);
  private readonly links = [...document.querySelectorAll<HTMLAnchorElement>("[data-child-route]")];
  private shownPeriod: Period | null = null;

  constructor(actions: Actions) {
    this.child.addEventListener("change", () => actions.select(this.child.value));
    for (const button of this.ranges) {
      const { range } = button.dataset;
      if (range === "7d" || range === "30d" || range === "3m") {
        button.addEventListener("click", () => actions.preset(range));
      }
    }
    this.custom.addEventListener("click", actions.custom);
    this.form.addEventListener("submit", (event) => {
      event.preventDefault();
      actions.submit(this.start.value, this.end.value);
    });
    this.form.addEventListener("input", () => this.dateIssue(null));
    control("cancel", HTMLButtonElement).addEventListener("click", actions.cancel);
    this.refresh.addEventListener("click", actions.refresh);
  }

  setDirectory(children: readonly ChildChoice[], childId: string | null): void {
    this.child.replaceChildren(new Option("选择孩子", ""));
    this.child.options[0]?.setAttribute("disabled", "");
    for (const child of children) this.child.add(new Option(child.nickname, child.childId));
    this.child.value = childId ?? "";
    this.child.disabled = !children.length;
    this.directory.hidden = !children.length;
    this.filters.hidden = childId === null;
  }

  setLinks(childId: string | null, range: Range | null): void {
    for (const link of this.links) {
      if (link.dataset.childRoute) link.href = childPath(link.dataset.childRoute, childId);
    }
    this.account.href = trendsAccountPath(childId, range);
  }

  setRange(kind: Range["kind"]): void {
    for (const button of this.ranges) {
      button.setAttribute("aria-pressed", String(button.dataset.range === kind));
    }
  }

  openCustom(window?: Pick<Period, "start" | "end">, focus = false): void {
    if (this.form.hidden) {
      const prefill = window ?? this.shownPeriod;
      this.start.value = prefill?.start ?? "";
      this.end.value = prefill?.end ?? "";
    }
    this.form.hidden = false;
    this.custom.setAttribute("aria-expanded", "true");
    if (focus) this.start.focus();
  }

  closeCustom(focus = false): void {
    this.form.hidden = true;
    this.custom.setAttribute("aria-expanded", "false");
    this.start.value = this.end.value = "";
    this.dateIssue(null);
    if (focus) this.custom.focus();
  }

  dateIssue(issue: DateIssue | null, focus = false): void {
    this.dateError.textContent = issue?.message ?? "";
    this.start.setAttribute(
      "aria-invalid",
      String(issue?.field === "start" || issue?.field === "both"),
    );
    this.end.setAttribute(
      "aria-invalid",
      String(issue?.field === "end" || issue?.field === "both"),
    );
    if (issue && focus) (issue.field === "end" ? this.end : this.start).focus();
  }

  loading(busy: boolean): void {
    this.refresh.disabled = busy;
    this.refresh.setAttribute("aria-busy", String(busy));
    const label = this.refresh.querySelector("span");
    if (label) label.textContent = busy ? "正在读取趋势…" : "刷新当前趋势";
  }

  notice(message: string, signIn = false): void {
    this.feedback.hidden = !message;
    this.status.textContent = message;
    this.account.hidden = !signIn;
  }

  clear(resetMetric = false): void {
    this.results.hidden = true;
    this.shownPeriod = null;
    this.chart.clear(resetMetric);
    this.period.textContent = this.baseline.textContent = this.assessment.textContent = "";
    this.comparison.replaceChildren();
    this.updated.textContent = "";
    this.updated.removeAttribute("datetime");
  }

  show(data: Trends): void {
    this.shownPeriod = data.period;
    this.period.textContent = `${periodText(data.period)} · 家庭时区 ${data.period.timezone}`;
    const previous = previousPeriod(data.period);
    this.baseline.textContent = previous
      ? `上期 ${periodText(previous)}`
      : "暂无可用的上一等长周期";
    const pending = data.comparison.some(
      ({ current }) => current.reason === "ASSESSMENT_UNAVAILABLE",
    );
    this.assessment.hidden = !pending;
    this.assessment.textContent = pending
      ? "能力指标以审核通过的评估样本为准。样本不足的指标暂无法评估。"
      : "";
    this.updated.dateTime = data.updatedAt;
    this.updated.textContent = updatedText(data.updatedAt, data.period.timezone);
    this.comparison.replaceChildren(...data.comparison.map(comparisonCard));
    this.results.hidden = false;
    this.chart.show(data);
  }
}
