import {
  isList,
  isPositiveInteger,
  isText,
  isTimestamp,
  isUuid,
  noLaterThan,
  nullable,
  onlyKeys,
} from "../grants/api/primitives.ts";
import { isDay, object } from "../plans/contracts.ts";
import { reportActions, reportStatuses } from "./contracts.ts";
import type { ReportScore, ReportScoreSource, ReportVersion } from "./contracts.ts";

const reportFields = [
  "reportId",
  "reportVersionId",
  "childId",
  "orgId",
  "assessmentId",
  "version",
  "revision",
  "status",
  "conclusion",
  "period",
  "scores",
  "scoreSource",
  "authorId",
  "submittedBy",
  "reviewedBy",
  "reviewedAt",
  "signedBy",
  "signedAt",
  "returnReason",
  "snapshotHash",
  "notificationEventId",
  "updatedAt",
  "actions",
] as const satisfies readonly (keyof ReportVersion)[];

const scoreFields = [
  "key",
  "value",
  "unit",
  "sampleCount",
  "period",
  "calculationVersion",
  "updatedAt",
  "numerator",
  "denominator",
] as const satisfies readonly (keyof ReportScore)[];

const sourceFields = [
  "scaleId",
  "scaleVersionId",
  "scaleTitle",
  "version",
  "reviewRef",
  "completedAt",
  "method",
  "numerator",
  "denominator",
  "sampleCount",
] as const satisfies readonly (keyof ReportScoreSource)[];

function finite(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function string(value: unknown): value is string {
  return typeof value === "string";
}

function period<Zone extends "tz" | "timezone">(
  value: unknown,
  zone: Zone,
): value is Record<"start" | "end" | Zone, string> {
  if (!object(value) || !onlyKeys(value, ["start", "end", zone]) || !isText(value[zone]))
    return false;
  const { start, end } = value;
  return isDay(start) && isDay(end)
    ? start <= end
    : isTimestamp(start) && isTimestamp(end) && noLaterThan(start, end);
}

function scoreNumbers(value: Record<string, unknown>): boolean {
  return (
    finite(value.numerator) &&
    finite(value.denominator) &&
    value.denominator > 0 &&
    isPositiveInteger(value.sampleCount)
  );
}

function isScore(value: unknown): value is ReportScore {
  return (
    object(value) &&
    onlyKeys(value, scoreFields) &&
    value.key === "assessmentScore" &&
    finite(value.value) &&
    value.unit === "score" &&
    period(value.period, "timezone") &&
    isText(value.calculationVersion) &&
    isTimestamp(value.updatedAt) &&
    scoreNumbers(value)
  );
}

function isScoreSource(value: unknown): value is ReportScoreSource {
  return (
    object(value) &&
    onlyKeys(value, sourceFields) &&
    isUuid(value.scaleId) &&
    isUuid(value.scaleVersionId) &&
    isText(value.scaleTitle) &&
    isPositiveInteger(value.version) &&
    isUuid(value.reviewRef) &&
    isTimestamp(value.completedAt) &&
    (value.method === "sum" || value.method === "mean") &&
    scoreNumbers(value)
  );
}

export function isReportVersion(value: unknown): value is ReportVersion {
  return (
    object(value) &&
    onlyKeys(value, reportFields) &&
    isUuid(value.reportId) &&
    isUuid(value.reportVersionId) &&
    isUuid(value.childId) &&
    isUuid(value.orgId) &&
    isUuid(value.assessmentId) &&
    isPositiveInteger(value.version) &&
    isPositiveInteger(value.revision) &&
    reportStatuses.some((status) => status === value.status) &&
    nullable(value.conclusion, string) &&
    period(value.period, "tz") &&
    isList(value.scores, isScore) &&
    isScoreSource(value.scoreSource) &&
    nullable(value.authorId, isUuid) &&
    nullable(value.submittedBy, isUuid) &&
    nullable(value.reviewedBy, isUuid) &&
    nullable(value.reviewedAt, isTimestamp) &&
    nullable(value.signedBy, isUuid) &&
    nullable(value.signedAt, isTimestamp) &&
    nullable(value.returnReason, string) &&
    nullable(value.snapshotHash, isText) &&
    nullable(value.notificationEventId, isUuid) &&
    isTimestamp(value.updatedAt) &&
    Array.isArray(value.actions) &&
    value.actions.every((entry: unknown) => reportActions.some((action) => action === entry))
  );
}
