import { isList, isPositiveInteger, isText, isUuid } from "../../grants/api/primitives.ts";
import type { Period } from "../../parent-overview/contracts.ts";
import { isCalendarDay } from "../../parent-trends/dates.ts";
import { number } from "../../parent-trends/format.ts";
import { object } from "../../plans/contracts.ts";

export const capabilityLabels = {
  pronunciationClarity: "发音清晰度",
  wordExpression: "词语表达",
  sentenceExpression: "句子表达",
} as const;

const groupCalculationVersion = "arithmetic-mean-per-report-v1";

export interface CapabilitySummary {
  readonly value: number;
  readonly sampleCount: number;
  readonly reportCount: number;
  readonly childCount: number;
}

export interface CapabilityPoint extends CapabilitySummary {
  readonly start: string;
  readonly end: string;
  readonly reportVersionId: null;
}

export interface CapabilitySeries {
  readonly metric: keyof typeof capabilityLabels;
  readonly scaleVersionId: string;
  readonly scaleVersion: number;
  readonly scaleTitle: string;
  readonly aggregation: "mean" | "sum";
  readonly calculationVersion: typeof groupCalculationVersion;
  readonly summary: CapabilitySummary;
  readonly points: readonly CapabilityPoint[];
}

export function capabilityKey(series: CapabilitySeries): string {
  const { metric, scaleVersionId, scaleVersion, aggregation, calculationVersion } = series;
  return `${metric}/${scaleVersionId.toLowerCase()}/${scaleVersion}/${aggregation}/${calculationVersion}`;
}

function isSummary(value: unknown): value is CapabilitySummary {
  return (
    object(value) &&
    typeof value.value === "number" &&
    Number.isFinite(value.value) &&
    isPositiveInteger(value.sampleCount) &&
    isPositiveInteger(value.reportCount) &&
    isPositiveInteger(value.childCount) &&
    value.childCount <= value.reportCount &&
    value.reportCount <= value.sampleCount
  );
}

function isPoint(value: unknown): value is CapabilityPoint {
  return (
    object(value) &&
    isCalendarDay(value.start) &&
    isCalendarDay(value.end) &&
    value.start <= value.end &&
    value.reportVersionId === null &&
    isSummary(value)
  );
}

function isSeries(value: unknown): value is CapabilitySeries {
  return (
    object(value) &&
    typeof value.metric === "string" &&
    Object.hasOwn(capabilityLabels, value.metric) &&
    isUuid(value.scaleVersionId) &&
    isPositiveInteger(value.scaleVersion) &&
    isText(value.scaleTitle) &&
    (value.aggregation === "mean" || value.aggregation === "sum") &&
    value.calculationVersion === groupCalculationVersion &&
    isSummary(value.summary) &&
    isList(value.points, isPoint) &&
    value.points.length > 0
  );
}

export function isCapabilitySeries(value: unknown, period: Period): value is CapabilitySeries[] {
  return (
    isList(value, isSeries) &&
    new Set(value.map(capabilityKey)).size === value.length &&
    value.every(({ points }) =>
      points.every((point, index) => {
        const previous = points[index - 1];
        return (
          period.start <= point.start &&
          point.end <= period.end &&
          (!previous || previous.end < point.start)
        );
      }),
    )
  );
}

export function capabilitySourceText({ scaleTitle, scaleVersion, aggregation }: CapabilitySeries) {
  const method = aggregation === "mean" ? "平均分" : "总分";
  return `${scaleTitle} · 第 ${number.format(scaleVersion)} 版 · 量表按${method}计分`;
}

export function capabilityCountsText({ sampleCount, reportCount, childCount }: CapabilitySummary) {
  return [
    `有效评分题 ${number.format(sampleCount)} 道`,
    `签发报告 ${number.format(reportCount)} 份`,
    `儿童 ${number.format(childCount)} 人`,
  ].join(" · ");
}
