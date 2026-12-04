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
import { reportActions, reportScoreLabels, reportStatuses } from "./contracts.ts";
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

const capabilityScoreFields = [...scoreFields, "method"] as const;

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

function isScoreMethod(value: unknown): value is ReportScoreSource["method"] {
  return value === "sum" || value === "mean";
}

function isScore(value: unknown): value is ReportScore {
  if (
    !object(value) ||
    !finite(value.value) ||
    value.unit !== "score" ||
    !period(value.period, "timezone") ||
    !isText(value.calculationVersion) ||
    !isTimestamp(value.updatedAt) ||
    !scoreNumbers(value)
  )
    return false;
  const { key } = value;
  return key === "assessmentScore"
    ? onlyKeys(value, scoreFields)
    : typeof key === "string" &&
        Object.hasOwn(reportScoreLabels, key) &&
        onlyKeys(value, capabilityScoreFields) &&
        isScoreMethod(value.method);
}

function isReportScores(
  value: unknown,
  source: ReportScoreSource,
): value is ReportVersion["scores"] {
  if (!isList(value, isScore)) return false;
  if (value.length === 0) return true;
  const [total, ...capabilities] = value;
  if (total?.key !== "assessmentScore") return false;

  const seen = new Set<ReportScore["key"]>();
  for (const score of capabilities) {
    if (
      !score ||
      score.key === "assessmentScore" ||
      seen.has(score.key) ||
      score.denominator !== (score.method === "sum" ? 1 : score.sampleCount) ||
      score.value !== score.numerator / score.denominator ||
      score.period.start !== total.period.start ||
      score.period.end !== total.period.end ||
      score.period.timezone !== total.period.timezone ||
      score.updatedAt !== total.updatedAt ||
      score.calculationVersion !==
        `assessment-capability-score/v1/${source.scaleVersionId}/${score.key}/${score.method}`
    )
      return false;
    seen.add(score.key);
  }
  return true;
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
    isScoreMethod(value.method) &&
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
    isScoreSource(value.scoreSource) &&
    isReportScores(value.scores, value.scoreSource) &&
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
