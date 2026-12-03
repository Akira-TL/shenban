import {
  isList,
  isRevision,
  isText,
  isTimestamp,
  isUuid,
  nullable,
} from "../grants/api/primitives.ts";
import {
  samePeriod,
  type Metric,
  type MetricKey,
  type Period,
} from "../parent-overview/contracts.ts";
import { object } from "../plans/contracts.ts";
import { isCalendarDay, previousPeriod, type Granularity } from "./dates.ts";

export const metricLabels: Readonly<Record<MetricKey, string>> = {
  trainingCompletionRate: "训练完成率",
  trainingDuration: "训练时长",
  pronunciationClarity: "发音清晰度",
  expressionAbility: "表达能力",
};

export const metricKeys = Object.keys(metricLabels).filter(isMetricKey);

const emptyReasons: Readonly<Record<MetricKey, Metric["reason"]>> = {
  trainingCompletionRate: "NO_SCHEDULE",
  trainingDuration: "NO_DURATION_DATA",
  pronunciationClarity: "ASSESSMENT_UNAVAILABLE",
  expressionAbility: "ASSESSMENT_UNAVAILABLE",
};

const comparisonReasons = [
  "CURRENT_UNAVAILABLE",
  "BASELINE_UNAVAILABLE",
  "BASELINE_ZERO",
  "FUTURE_WINDOW",
] as const;

export interface Comparison {
  readonly key: MetricKey;
  readonly current: Metric;
  readonly baseline: Metric | null;
  readonly delta: number | null;
  readonly deltaUnit: "percentage_points" | "ms" | "score" | null;
  readonly growthPercent: number | null;
  readonly reason: (typeof comparisonReasons)[number] | null;
}

export interface Trends {
  readonly childId: string;
  readonly today: string;
  readonly period: Period;
  readonly granularity: Granularity;
  readonly series: readonly Metric[];
  readonly comparison: readonly Comparison[];
  readonly updatedAt: string;
}

function isMetricKey(value: unknown): value is MetricKey {
  return typeof value === "string" && Object.hasOwn(metricLabels, value);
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

function isTimezone(timezone: string): boolean {
  try {
    new Intl.DateTimeFormat("zh-CN", { timeZone: timezone });
    return true;
  } catch {
    return false;
  }
}

function finite(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function isMetric(value: unknown): value is Metric {
  if (
    !object(value) ||
    !isMetricKey(value.key) ||
    !nullable(value.value, finite) ||
    !isRevision(value.sampleCount) ||
    !isPeriod(value.period) ||
    !nullable(value.calculationVersion, isText) ||
    !isTimestamp(value.updatedAt) ||
    !nullable(value.numerator, isRevision) ||
    !nullable(value.denominator, isRevision)
  )
    return false;

  const { key, unit, value: amount, numerator, denominator, reason } = value;
  if (amount !== null && (amount < 0 || (unit === "percent" && amount > 100))) return false;
  if (reason !== (amount === null ? emptyReasons[key] : null)) return false;
  if (key === "trainingCompletionRate") {
    return (
      unit === "percent" &&
      (denominator !== 0 || amount === null) &&
      (numerator === null || denominator === null || numerator <= denominator)
    );
  }
  if (key === "trainingDuration") return unit === "ms";
  return unit === "score" || unit === "percent";
}

function isComparison(value: unknown): value is Comparison {
  if (
    !object(value) ||
    !isMetricKey(value.key) ||
    !isMetric(value.current) ||
    !nullable(value.baseline, isMetric) ||
    !nullable(value.delta, finite) ||
    !nullable(value.growthPercent, finite) ||
    !(value.reason === null || comparisonReasons.some((reason) => reason === value.reason))
  )
    return false;

  const { key, current, baseline, delta, deltaUnit, growthPercent, reason } = value;
  if (key !== current.key || (baseline && baseline.key !== key)) return false;
  const unit = current.unit === "percent" ? "percentage_points" : current.unit;
  if (deltaUnit !== (delta === null ? null : unit)) return false;
  if (reason === "FUTURE_WINDOW" || current.value === null || baseline?.value == null) {
    return delta === null && growthPercent === null;
  }
  return (
    (baseline.unit === current.unit || delta === null) &&
    (growthPercent === null || (baseline.value !== 0 && delta !== null))
  );
}

export function isTrends(value: unknown, keys: readonly MetricKey[]): value is Trends {
  if (
    !object(value) ||
    !isUuid(value.childId) ||
    !isCalendarDay(value.today) ||
    !isPeriod(value.period) ||
    !isTimezone(value.period.timezone) ||
    !(
      value.granularity === "day" ||
      value.granularity === "week" ||
      value.granularity === "month"
    ) ||
    !isList(value.series, isMetric) ||
    !isList(value.comparison, isComparison) ||
    !isTimestamp(value.updatedAt)
  )
    return false;

  const { period, series, comparison } = value;
  const periods = new Map<MetricKey, Period>();
  const baseline = previousPeriod(period);
  const units = new Map(comparison.map(({ key, current }) => [key, current.unit]));
  return (
    comparison.length === keys.length &&
    units.size === keys.length &&
    keys.every((key) => units.has(key)) &&
    comparison.every(
      (item) =>
        samePeriod(item.current.period, period) &&
        (item.baseline === null ||
          (baseline !== null && samePeriod(item.baseline.period, baseline))),
    ) &&
    series.every((item) => {
      const bucket = item.period;
      const last = periods.get(item.key);
      periods.set(item.key, bucket);
      return (
        units.get(item.key) === item.unit &&
        bucket.timezone === period.timezone &&
        period.start <= bucket.start &&
        bucket.end <= period.end &&
        (!last || last.end < bucket.start)
      );
    })
  );
}
