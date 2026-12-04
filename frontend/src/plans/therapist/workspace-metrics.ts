import { isRevision, isTimestamp, isUuid, sameId } from "../../grants/api/primitives.ts";
import { control } from "../../training-delivery/page.ts";
import { PlanError, request } from "../api.ts";
import { isDay, object } from "../contracts.ts";
import type { ChildSummary } from "../contracts.ts";

interface Count {
  readonly childCount: number;
  readonly pendingCount: number;
}

interface Completion {
  readonly childCount: number;
  readonly completed: number;
  readonly scheduled: number;
  readonly period: { readonly start: string; readonly end: string; readonly timezone: string };
}

interface Summary {
  readonly childCount: number;
  readonly assessments: Count | null;
  readonly reviews: Count | null;
  readonly training: Completion | null;
}

interface Scope {
  readonly orgId: string;
  readonly childId: string | null;
  readonly authorizedChildren: readonly ChildSummary[];
}

const metrics = control("therapist-metrics", HTMLDivElement);
const period = control("therapist-training-period", HTMLSelectElement);
const status = control("therapist-metrics-status", HTMLParagraphElement);
const retry = control("therapist-metrics-retry", HTMLButtonElement);
const children = control("therapist-count", HTMLParagraphElement);
const assessments = control("therapist-assessment-count", HTMLParagraphElement);
const reviews = control("therapist-review-count", HTMLParagraphElement);
const training = control("therapist-training-rate", HTMLParagraphElement);
const assessmentScope = control("therapist-assessment-count-scope", HTMLParagraphElement);
const reviewScope = control("therapist-review-count-scope", HTMLParagraphElement);
const trainingScope = control("therapist-training-rate-scope", HTMLParagraphElement);
const rate = new Intl.NumberFormat("zh-CN", { style: "percent", maximumFractionDigits: 1 });
const demoMetrics = {
  "7d": { assessments: 2, reviews: 1, completed: 3, scheduled: 4 },
  "30d": { assessments: 4, reviews: 2, completed: 13, scheduled: 16 },
} as const;

function count(value: unknown, children: number): value is Count {
  return (
    object(value) &&
    isRevision(value.childCount) &&
    value.childCount > 0 &&
    value.childCount <= children &&
    isRevision(value.pendingCount)
  );
}

function completion(value: unknown, children: number, days: number): value is Completion {
  if (
    !object(value) ||
    !isRevision(value.childCount) ||
    value.childCount === 0 ||
    value.childCount > children ||
    !isRevision(value.completed) ||
    !isRevision(value.scheduled) ||
    value.completed > value.scheduled
  )
    return false;
  const window = value.period;
  return (
    object(window) &&
    isDay(window.start) &&
    isDay(window.end) &&
    typeof window.timezone === "string" &&
    window.timezone.trim().length > 0 &&
    Date.parse(window.end) - Date.parse(window.start) === (days - 1) * 86_400_000
  );
}

async function read(scope: Scope, span: "7d" | "30d", signal: AbortSignal): Promise<Summary> {
  const query = new URLSearchParams({ period: span });
  if (scope.childId) query.set("childId", scope.childId);
  const { data } = await request(
    `/organizations/${scope.orgId}/therapist-overview?${query}`,
    scope.orgId,
    signal,
  );
  signal.throwIfAborted();
  if (
    !object(data) ||
    !isUuid(data.orgId) ||
    !sameId(data.orgId, scope.orgId) ||
    (scope.childId
      ? !isUuid(data.childId) || !sameId(data.childId, scope.childId) || data.childCount !== 1
      : data.childId !== null) ||
    !isTimestamp(data.asOf) ||
    !isRevision(data.childCount) ||
    (data.assessments !== null && !count(data.assessments, data.childCount)) ||
    (data.reviews !== null && !count(data.reviews, data.childCount)) ||
    (data.training !== null && !completion(data.training, data.childCount, span === "7d" ? 7 : 30))
  )
    throw new PlanError("无法核对当前工作台的统计范围。");
  return {
    childCount: data.childCount,
    assessments: data.assessments,
    reviews: data.reviews,
    training: data.training,
  };
}

function showCount(value: Count | null, total: HTMLElement, scope: HTMLElement): void {
  total.textContent = value ? String(value.pendingCount) : "暂无可读数据";
  scope.textContent = value ? `纳入 ${value.childCount} 名儿童` : "";
}

function show(value: Summary): void {
  children.textContent = `${value.childCount} 名`;
  showCount(value.assessments, assessments, assessmentScope);
  showCount(value.reviews, reviews, reviewScope);
  const current = value.training;
  if (current) {
    const { completed, scheduled } = current;
    training.textContent = scheduled ? rate.format(completed / scheduled) : "暂无计划任务";
    const window = `${current.period.start} 至 ${current.period.end} · ${current.period.timezone}`;
    const basis = `${completed} / ${scheduled} 项 · 纳入 ${current.childCount} 名儿童`;
    trainingScope.textContent = `${basis} · ${window}`;
  } else {
    training.textContent = "暂无可读数据";
  }
}

function showDemoMetrics(range: keyof typeof demoMetrics): void {
  const sample = demoMetrics[range];
  assessments.textContent = String(sample.assessments);
  reviews.textContent = String(sample.reviews);
  training.textContent = rate.format(sample.completed / sample.scheduled);
  trainingScope.textContent = `${sample.completed} / ${sample.scheduled} 项`;
}

export function clearWorkspaceMetrics(): void {
  for (const entry of [
    children,
    assessments,
    reviews,
    training,
    assessmentScope,
    reviewScope,
    trainingScope,
  ])
    entry.textContent = "";
  metrics.setAttribute("aria-busy", "false");
  status.textContent = "";
  retry.hidden = true;
}

export function showWorkspaceMetrics(scope: Scope, lifetime: AbortSignal): void {
  let active: AbortController | null = null;
  async function load(): Promise<void> {
    if (lifetime.aborted) return;
    active?.abort();
    active = new AbortController();
    const signal = AbortSignal.any([lifetime, active.signal]);
    clearWorkspaceMetrics();
    children.textContent = `${scope.authorizedChildren.length} 名`;
    const range = period.value === "30d" ? "30d" : "7d";
    if (document.body.hasAttribute("data-shenban-demo")) {
      showDemoMetrics(range);
      return;
    }
    metrics.setAttribute("aria-busy", "true");
    status.textContent = "正在读取工作台指标…";
    try {
      const summary = await read(scope, range, signal);
      signal.throwIfAborted();
      show(summary);
      status.textContent = "";
    } catch (error) {
      if (signal.aborted) return;
      status.textContent = error instanceof PlanError ? error.message : "暂时无法读取工作台指标。";
      retry.hidden = false;
    } finally {
      if (!signal.aborted) metrics.setAttribute("aria-busy", "false");
    }
  }

  period.addEventListener("change", () => void load(), { signal: lifetime });
  retry.addEventListener("click", () => void load(), { signal: lifetime });
  void load();
}
