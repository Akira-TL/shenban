import {
  isList,
  isText,
  isTimestamp,
  isUuid,
  sameId,
  uniqueIds,
} from "../grants/api/primitives.ts";
import { dayInZone, type Period } from "../parent-overview/contracts.ts";
import { isDay, object } from "../plans/contracts.ts";

export type AnalysisDates = Pick<Period, "start" | "end">;

export interface AnalysisExample {
  readonly attemptId: string;
  readonly itemId: string;
  readonly contentVersionId: string;
  readonly itemLabel: string;
  readonly submittedAt: string;
  readonly status: "unscored";
  readonly originalAudioUrl: string;
  readonly referenceAudioUrl: string | null;
}

export interface Analysis {
  readonly childId: string;
  readonly today: string;
  readonly period: Period;
  readonly updatedAt: string;
  readonly phonemes: readonly [];
  readonly errors: readonly [];
  readonly sampleCount: 0;
  readonly confidence: null;
  readonly algorithmVersion: null;
  readonly analysisVersion: null;
  readonly reason: "ASSESSMENT_UNAVAILABLE";
  readonly examples: readonly AnalysisExample[];
}

export function validDates(start: unknown, end: unknown): AnalysisDates | undefined {
  return isDay(start) && isDay(end) && start <= end ? { start, end } : undefined;
}

export function prefilledDates(search: URLSearchParams): AnalysisDates | null | undefined {
  const start = search.getAll("start");
  const end = search.getAll("end");
  if (!start.length && !end.length) return null;
  return start.length === 1 && end.length === 1 ? validDates(start[0], end[0]) : undefined;
}

function isPeriod(value: unknown): value is Period {
  if (!object(value) || !validDates(value.start, value.end) || !isText(value.timezone)) {
    return false;
  }
  try {
    new Intl.DateTimeFormat("zh-CN", { timeZone: value.timezone });
    return true;
  } catch {
    return false;
  }
}

function isExample(value: unknown): value is AnalysisExample {
  return (
    object(value) &&
    isUuid(value.attemptId) &&
    isUuid(value.itemId) &&
    isUuid(value.contentVersionId) &&
    isText(value.itemLabel) &&
    isTimestamp(value.submittedAt) &&
    value.status === "unscored" &&
    typeof value.originalAudioUrl === "string" &&
    (typeof value.referenceAudioUrl === "string" || value.referenceAudioUrl === null)
  );
}

export function isAnalysis(value: unknown): value is Analysis {
  return (
    object(value) &&
    isUuid(value.childId) &&
    isDay(value.today) &&
    isPeriod(value.period) &&
    isTimestamp(value.updatedAt) &&
    Array.isArray(value.phonemes) &&
    !value.phonemes.length &&
    Array.isArray(value.errors) &&
    !value.errors.length &&
    value.sampleCount === 0 &&
    value.confidence === null &&
    value.algorithmVersion === null &&
    value.analysisVersion === null &&
    value.reason === "ASSESSMENT_UNAVAILABLE" &&
    isList(value.examples, isExample) &&
    uniqueIds(value.examples.map((example) => example.attemptId))
  );
}

const recordingPath = /^\/api\/v1\/recordings\/([^/]+)\/media\?purpose=service$/;
const referencePath = /^\/api\/v1\/contents\/([^/]+)\/assets\/([^/]+)$/;

export function isOriginalAudio(path: string): boolean {
  const recordingId = recordingPath.exec(path)?.[1];
  return isUuid(recordingId) && path === `/api/v1/recordings/${recordingId}/media?purpose=service`;
}

export function isReferenceAudio(path: string, expectedVersion: string): boolean {
  const [, version, assetId] = referencePath.exec(path) ?? [];
  return (
    isUuid(version) &&
    isUuid(assetId) &&
    sameId(version, expectedVersion) &&
    path === `/api/v1/contents/${version}/assets/${assetId}`
  );
}

export function authorizedExamples(data: Analysis): readonly AnalysisExample[] {
  const { start, end, timezone } = data.period;
  return data.examples
    .filter((example) => {
      if (!isOriginalAudio(example.originalAudioUrl)) return false;
      const day = dayInZone(Date.parse(example.submittedAt), timezone);
      return day >= start && day <= end;
    })
    .map((example) => {
      const { referenceAudioUrl, contentVersionId } = example;
      return referenceAudioUrl && isReferenceAudio(referenceAudioUrl, contentVersionId)
        ? example
        : { ...example, referenceAudioUrl: null };
    });
}
