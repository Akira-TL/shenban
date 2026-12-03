import {
  isList,
  isPositiveInteger,
  isRevision,
  isText,
  isTimestamp,
  isUuid,
  nullable,
  sameId,
  uniqueIds,
} from "../grants/api/primitives.ts";
import { isDay, object } from "../plans/contracts.ts";
import { isTaskInstance, type TaskInstance } from "../training-delivery/contracts.ts";

export const ranges = { 1: "今日", 7: "近7天", 30: "近30天" } as const;
export type Range = keyof typeof ranges;

export interface Period {
  readonly start: string;
  readonly end: string;
  readonly timezone: string;
}

const metricKeys = [
  "trainingCompletionRate",
  "trainingDuration",
  "pronunciationClarity",
  "expressionAbility",
] as const;

export type MetricKey = (typeof metricKeys)[number];

export interface Metric {
  readonly key: MetricKey;
  readonly value: number | null;
  readonly unit: "percent" | "ms" | "score";
  readonly sampleCount: number;
  readonly period: Period;
  readonly calculationVersion: string | null;
  readonly updatedAt: string;
  readonly reason: "NO_SCHEDULE" | "NO_DURATION_DATA" | "ASSESSMENT_UNAVAILABLE" | null;
  readonly numerator: number | null;
  readonly denominator: number | null;
}

interface ActivePlan {
  readonly planVersionId: string;
  readonly version: number;
  readonly goal: string;
}

export type Overview = {
  readonly childId: string;
  readonly period: Period;
  readonly today: string;
  readonly metrics: readonly Metric[];
  readonly activePlan: ActivePlan | null;
  readonly todayTasks: readonly TaskInstance[];
  readonly updatedAt: string;
  readonly stale: false;
} & (
  | { readonly reportStatus: "available"; readonly recentReportId: string }
  | { readonly reportStatus: "unavailable"; readonly recentReportId: null }
);

export function periodFor(range: Range, today: string, timezone: string): Period {
  const first = new Date(`${today}T00:00:00Z`);
  first.setUTCDate(first.getUTCDate() - range + 1);
  return { start: first.toISOString().slice(0, 10), end: today, timezone };
}

export function dayInZone(timestamp: number, timezone: string): string {
  const parts = new Intl.DateTimeFormat("zh-CN", {
    timeZone: timezone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(timestamp);
  return ["year", "month", "day"]
    .map((name) => parts.find((part) => part.type === name)?.value)
    .join("-");
}

export function samePeriod(left: Period, right: Period): boolean {
  return left.start === right.start && left.end === right.end && left.timezone === right.timezone;
}

function isTimezone(value: unknown): value is string {
  if (
    typeof value !== "string" ||
    !/^[A-Za-z][A-Za-z0-9_+-]*(?:\/[A-Za-z0-9_+.-]+)*$/.test(value)
  ) {
    return false;
  }
  try {
    new Intl.DateTimeFormat("zh-CN", { timeZone: value });
    return true;
  } catch {
    return false;
  }
}

function isPeriod(value: unknown): value is Period {
  return (
    object(value) &&
    isDay(value.start) &&
    isDay(value.end) &&
    value.start <= value.end &&
    isTimezone(value.timezone)
  );
}

function isNonnegative(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0;
}

function isMetric(value: unknown): value is Metric {
  if (
    !object(value) ||
    !isRevision(value.sampleCount) ||
    !isPeriod(value.period) ||
    !nullable(value.calculationVersion, isText) ||
    !isTimestamp(value.updatedAt) ||
    !nullable(value.value, isNonnegative) ||
    !nullable(value.numerator, isRevision) ||
    !nullable(value.denominator, isRevision)
  ) {
    return false;
  }
  const { key, unit, value: measure, reason, numerator, denominator } = value;
  if (key === "trainingCompletionRate") {
    if (unit !== "percent") return false;
    if (denominator === 0) return measure === null && reason === "NO_SCHEDULE";
    return (
      denominator !== null &&
      numerator !== null &&
      numerator <= denominator &&
      measure !== null &&
      measure <= 100 &&
      (measure === 0) === (numerator === 0) &&
      reason === null
    );
  }
  if (key === "trainingDuration") {
    return unit === "ms" && reason === (measure === null ? "NO_DURATION_DATA" : null);
  }
  return (
    (key === "pronunciationClarity" || key === "expressionAbility") &&
    (unit === "score" || (unit === "percent" && (measure === null || measure <= 100))) &&
    reason === (measure === null ? "ASSESSMENT_UNAVAILABLE" : null)
  );
}

function isActivePlan(value: unknown): value is ActivePlan {
  return (
    object(value) &&
    isUuid(value.planVersionId) &&
    isPositiveInteger(value.version) &&
    isText(value.goal)
  );
}

export function isOverview(value: unknown): value is Overview {
  if (
    !object(value) ||
    !isUuid(value.childId) ||
    !isPeriod(value.period) ||
    !isDay(value.today) ||
    !isTimestamp(value.updatedAt) ||
    !isList(value.metrics, isMetric) ||
    !isList(value.todayTasks, isTaskInstance) ||
    !nullable(value.activePlan, isActivePlan) ||
    !(
      (value.reportStatus === "available" && isUuid(value.recentReportId)) ||
      (value.reportStatus === "unavailable" && value.recentReportId === null)
    ) ||
    value.stale !== false
  ) {
    return false;
  }
  const { childId, period, today, metrics, todayTasks } = value;
  return (
    metrics.length === metricKeys.length &&
    new Set(metrics.map((metric) => metric.key)).size === metricKeys.length &&
    metrics.every((metric) => samePeriod(metric.period, period)) &&
    uniqueIds(todayTasks.map((task) => task.taskInstanceId)) &&
    todayTasks.every((task) => sameId(task.childId, childId) && task.scheduledDate === today)
  );
}
