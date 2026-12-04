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
  "BASELINE_NEGATIVE",
  "FUTURE_WINDOW",
] as const;

export interface AssessmentSource {
  readonly metric: "pronunciationClarity" | "wordExpression" | "sentenceExpression";
  readonly scaleVersionId: string;
  readonly scaleVersion: number;
  readonly scaleTitle: string;
  readonly method: "mean" | "sum";
}

export interface TrendMetric extends Metric {
  readonly assessmentSource?: AssessmentSource | null;
  readonly reportCount?: number | null;
}

export interface Comparison {
  readonly key: MetricKey;
  readonly current: TrendMetric;
  readonly baseline: TrendMetric | null;
  readonly delta: number | null;
  readonly deltaUnit: "percentage_points" | "ms" | "score" | null;
  readonly growthPercent: number | null;
  readonly reason: (typeof comparisonReasons)[number] | null;
}

export interface Trends {
  readonly childId: string;
  readonly reportVersionId?: string;
  readonly today: string;
  readonly period: Period;
  readonly granularity: Granularity;
  readonly series: readonly TrendMetric[];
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

function isAssessmentSource(value: unknown): value is AssessmentSource {
  return (
    object(value) &&
    (value.metric === "pronunciationClarity" ||
      value.metric === "wordExpression" ||
      value.metric === "sentenceExpression") &&
    isUuid(value.scaleVersionId) &&
    isRevision(value.scaleVersion) &&
    value.scaleVersion > 0 &&
    isText(value.scaleTitle) &&
    (value.method === "mean" || value.method === "sum")
  );
}

export function metricGroup({ key, assessmentSource }: TrendMetric): string {
  if (!assessmentSource) return key;
  const { metric, scaleVersionId, method } = assessmentSource;
  return `${key}/${metric}/${scaleVersionId.toLowerCase()}/${method}`;
}

function sameScaleDetails(left: AssessmentSource, right: AssessmentSource): boolean {
  return left.scaleVersion === right.scaleVersion && left.scaleTitle === right.scaleTitle;
}

function sameGroup(left: TrendMetric, right: TrendMetric): boolean {
  if (left.unit !== right.unit || metricGroup(left) !== metricGroup(right)) return false;
  const source = left.assessmentSource;
  const other = right.assessmentSource;
  return (
    !source ||
    (!!other &&
      sameScaleDetails(source, other) &&
      left.calculationVersion === right.calculationVersion)
  );
}

function isMetric(value: unknown): value is TrendMetric {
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

  const { key, unit, value: amount, numerator, denominator, reason, sampleCount } = value;
  const { assessmentSource, reportCount } = value;
  if (assessmentSource != null && !isAssessmentSource(assessmentSource)) return false;
  if (reportCount != null && !isRevision(reportCount)) return false;
  if (reason !== (amount === null ? emptyReasons[key] : null)) return false;
  if (assessmentSource != null) {
    const sourceKey =
      assessmentSource.metric === "pronunciationClarity"
        ? "pronunciationClarity"
        : "expressionAbility";
    return (
      key === sourceKey &&
      unit === "score" &&
      numerator === null &&
      denominator === null &&
      value.calculationVersion !== null &&
      isRevision(reportCount) &&
      (amount === null
        ? sampleCount === 0 && reportCount === 0
        : reportCount > 0 && reportCount <= sampleCount)
    );
  }

  if (amount !== null && (amount < 0 || (unit === "percent" && amount > 100))) return false;
  if (key === "trainingCompletionRate") {
    return (
      unit === "percent" &&
      reportCount == null &&
      (denominator !== 0 || amount === null) &&
      (numerator === null || denominator === null || numerator <= denominator)
    );
  }
  if (key === "trainingDuration") return unit === "ms" && reportCount == null;
  return (
    (unit === "score" || unit === "percent") &&
    reportCount == null &&
    (amount !== null || sampleCount === 0)
  );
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
  if (key !== current.key || (baseline && !sameGroup(current, baseline))) return false;
  if (reason === "BASELINE_NEGATIVE" && !current.assessmentSource) return false;
  const unit = current.unit === "percent" ? "percentage_points" : current.unit;
  if (deltaUnit !== (delta === null ? null : unit)) return false;
  if (reason === "FUTURE_WINDOW" || current.value === null || baseline?.value == null) {
    return delta === null && growthPercent === null;
  }
  return growthPercent === null || (baseline.value > 0 && delta !== null);
}

function sameAmount(actual: number | null, expected: number): boolean {
  if (actual === null || !finite(expected)) return false;
  const tolerance = 8 * Number.EPSILON * Math.max(Math.abs(actual), Math.abs(expected));
  return Math.abs(actual - expected) <= tolerance;
}

function assessmentComparisonMatches(item: Comparison, today: string): boolean {
  const { current, baseline, delta, growthPercent, reason } = item;
  const prior = baseline?.value ?? null;
  if (current.value === null && prior === null) return false;
  if (current.period.end > today) return reason === "FUTURE_WINDOW";
  if (current.value === null) return reason === "CURRENT_UNAVAILABLE";
  if (prior === null) return reason === "BASELINE_UNAVAILABLE";

  const difference = current.value - prior;
  if (!sameAmount(delta, difference)) return false;
  if (prior <= 0) {
    return (
      growthPercent === null && reason === (prior === 0 ? "BASELINE_ZERO" : "BASELINE_NEGATIVE")
    );
  }
  return reason === null && sameAmount(growthPercent, (100 * difference) / prior);
}

function comparisonGroups(
  comparison: readonly Comparison[],
  keys: readonly MetricKey[],
  period: Period,
  today: string,
): ReadonlyMap<string, TrendMetric> | null {
  const requested = new Set(keys);
  const seen = new Set<MetricKey>();
  const assessed = new Set<MetricKey>();
  const scales = new Map<string, AssessmentSource>();
  const groups = new Map<string, TrendMetric>();
  const preceding = previousPeriod(period);
  for (const item of comparison) {
    const { key, current, baseline } = item;
    const group = metricGroup(current);
    if (
      !requested.has(key) ||
      groups.has(group) ||
      !samePeriod(current.period, period) ||
      (baseline && (!preceding || !samePeriod(baseline.period, preceding)))
    )
      return null;

    const source = current.assessmentSource;
    if (source) {
      const id = source.scaleVersionId.toLowerCase();
      const scale = scales.get(id);
      if (
        !assessmentComparisonMatches(item, today) ||
        (scale && !sameScaleDetails(source, scale))
      ) {
        return null;
      }
      scales.set(id, source);
      assessed.add(key);
    }
    seen.add(key);
    groups.set(group, current);
  }
  if (seen.size !== keys.length || [...assessed].some((key) => groups.has(key))) return null;
  return groups;
}

export function isTrends(value: unknown, keys: readonly MetricKey[]): value is Trends {
  if (
    !object(value) ||
    !isUuid(value.childId) ||
    (value.reportVersionId !== undefined && !isUuid(value.reportVersionId)) ||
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

  const { period, today, series, comparison } = value;
  const groups = comparisonGroups(comparison, keys, period, today);
  if (!groups) return false;

  const periods = new Map<string, Period>();
  return series.every((item) => {
    const group = metricGroup(item);
    const current = groups.get(group);
    const bucket = item.period;
    const last = periods.get(group);
    periods.set(group, bucket);
    return (
      !!current &&
      sameGroup(current, item) &&
      (!item.assessmentSource || item.value === null || current.value !== null) &&
      bucket.timezone === period.timezone &&
      period.start <= bucket.start &&
      bucket.end <= period.end &&
      (!last || last.end < bucket.start)
    );
  });
}
