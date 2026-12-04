import {
  isList,
  isPositiveInteger,
  isRevision,
  isText,
  isTimestamp,
  isUuid,
  nullable,
  uniqueIds,
} from "../../grants/api/primitives.ts";
import { samePeriod, type Metric, type Period } from "../../parent-overview/contracts.ts";
import { metricKeys } from "../../parent-trends/contracts.ts";
import { isCalendarDay, type Granularity } from "../../parent-trends/dates.ts";
import { object } from "../../plans/contracts.ts";
import { isCapabilitySeries, type CapabilitySeries } from "./capabilities.ts";

export const trainingMetricKeys = ["trainingCompletionRate", "trainingDuration"] as const;

export interface Group {
  readonly groupId: string;
  readonly name: string;
  readonly revision: number;
}

export interface Groups {
  readonly orgId: string;
  readonly name: string;
  readonly timezone: string;
  readonly today: string;
  readonly groups: readonly Group[];
}

interface MetricBucket {
  readonly period: Period;
  readonly metrics: readonly Metric[];
}

export interface OrganizationMetrics extends MetricBucket {
  readonly orgId: string;
  readonly groupId: string | null;
  readonly childId?: string | null;
  readonly granularity: Granularity;
  readonly authorizedChildCount: number;
  readonly inTrainingChildCount: number;
  readonly activePlanCount: number | null;
  readonly openCollaborationCount: number | null;
  readonly series: readonly MetricBucket[];
  readonly capabilitySeries?: readonly CapabilitySeries[];
}

function isTimezone(value: unknown): value is string {
  if (!isText(value)) return false;
  try {
    new Intl.DateTimeFormat("zh-CN", { timeZone: value });
    return true;
  } catch {
    return false;
  }
}

function isGroup(value: unknown): value is Group {
  return (
    object(value) &&
    isUuid(value.groupId) &&
    isText(value.name) &&
    isPositiveInteger(value.revision)
  );
}

export function isGroups(value: unknown): value is Groups {
  return (
    object(value) &&
    isUuid(value.orgId) &&
    isText(value.name) &&
    isTimezone(value.timezone) &&
    isCalendarDay(value.today) &&
    isList(value.groups, isGroup) &&
    uniqueIds(value.groups.map((group) => group.groupId))
  );
}

function isPeriod(value: unknown): value is Period {
  return (
    object(value) &&
    isCalendarDay(value.start) &&
    isCalendarDay(value.end) &&
    value.start <= value.end &&
    isText(value.timezone)
  );
}

function nonnegative(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0;
}

function isMetric(value: unknown): value is Metric {
  if (
    !object(value) ||
    !nullable(value.value, nonnegative) ||
    !isRevision(value.sampleCount) ||
    !isPeriod(value.period) ||
    !nullable(value.calculationVersion, isText) ||
    !isTimestamp(value.updatedAt) ||
    !nullable(value.numerator, isRevision) ||
    !nullable(value.denominator, isRevision)
  ) {
    return false;
  }
  const { key, unit, value: amount, reason, numerator, denominator } = value;
  if (key === "trainingCompletionRate") {
    if (unit !== "percent") return false;
    if (amount === null) return reason === "NO_SCHEDULE" && (denominator ?? 0) === 0;
    return (
      amount <= 100 &&
      reason === null &&
      denominator !== null &&
      denominator > 0 &&
      numerator !== null &&
      numerator <= denominator &&
      (amount === 0) === (numerator === 0)
    );
  }
  if (key === "trainingDuration") {
    return unit === "ms" && reason === (amount === null ? "NO_DURATION_DATA" : null);
  }
  return (
    (key === "pronunciationClarity" || key === "expressionAbility") &&
    (unit === "score" || (unit === "percent" && (amount === null || amount <= 100))) &&
    reason === (amount === null ? "ASSESSMENT_UNAVAILABLE" : null)
  );
}

function isBucket(value: unknown): value is MetricBucket {
  if (!object(value)) return false;
  const { metrics, period } = value;
  return (
    isPeriod(period) &&
    isList(metrics, isMetric) &&
    metrics.length === metricKeys.length &&
    new Set(metrics.map((metric) => metric.key)).size === metricKeys.length &&
    metrics.every((metric) => samePeriod(metric.period, period))
  );
}

export function isOrganizationMetrics(value: unknown): value is OrganizationMetrics {
  if (
    !object(value) ||
    !isUuid(value.orgId) ||
    !nullable(value.groupId, isUuid) ||
    (value.childId !== undefined && !nullable(value.childId, isUuid)) ||
    (value.granularity !== "day" &&
      value.granularity !== "week" &&
      value.granularity !== "month") ||
    !isRevision(value.authorizedChildCount) ||
    !isRevision(value.inTrainingChildCount) ||
    value.inTrainingChildCount > value.authorizedChildCount ||
    !nullable(value.activePlanCount, isRevision) ||
    !nullable(value.openCollaborationCount, isRevision) ||
    !isList(value.series, isBucket) ||
    !isBucket(value)
  ) {
    return false;
  }
  const { period, series, metrics } = value;
  if (value.capabilitySeries !== undefined && !isCapabilitySeries(value.capabilitySeries, period)) {
    return false;
  }
  const units = new Map(metrics.map((metric) => [metric.key, metric.unit]));
  return series.every((bucket, index) => {
    const previous = series[index - 1];
    return (
      bucket.period.timezone === period.timezone &&
      period.start <= bucket.period.start &&
      bucket.period.end <= period.end &&
      (!previous || previous.period.end < bucket.period.start) &&
      bucket.metrics.every((metric) => units.get(metric.key) === metric.unit)
    );
  });
}
