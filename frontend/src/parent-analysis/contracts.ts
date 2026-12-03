import {
  isList,
  isText,
  isTimestamp,
  isUuid,
  nullable,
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
  readonly status: "unscored" | "scored";
  readonly originalAudioUrl: string;
  readonly referenceAudioUrl: string | null;
}

export type MissingReason =
  "ASSESSMENT_UNAVAILABLE" | "NO_RESULTS" | "INSUFFICIENT_SAMPLES" | "INCOMPARABLE_VERSIONS";

type MetricReason = "NO_RESULTS" | "INSUFFICIENT_SAMPLES";

export interface AnalysisVersion {
  readonly analysisVersion: string;
  readonly calculationVersion: "arithmetic_mean_per_recording";
  readonly modelLabel: string;
  readonly algorithmVersion: string;
  readonly policyVersionId: string;
  readonly validationReportId: string;
  readonly professionalApprovalId: string;
  readonly analysisApprovalId: string;
  readonly sampleCount: number;
  readonly latestEvaluatedAt: string;
}

export interface PracticeScore {
  readonly value: number | null;
  readonly scaleLabel: string;
  readonly scaleMin: number;
  readonly scaleMax: number;
  readonly minimumSamples: number;
  readonly reason: MetricReason | null;
}

export interface PhonemeMetric {
  readonly phoneme: string;
  readonly value: number | null;
  readonly sampleCount: number;
  readonly needsPracticeCount: number | null;
  readonly minimumSamples: number;
  readonly reason: MetricReason | null;
}

export interface Analysis {
  readonly childId: string;
  readonly today: string;
  readonly period: Period;
  readonly updatedAt: string;
  readonly phonemes: readonly PhonemeMetric[];
  readonly errors: readonly [];
  readonly errorReason: "ERROR_TYPES_UNAVAILABLE";
  readonly sampleCount: number;
  readonly confidence: null;
  readonly algorithmVersion: string | null;
  readonly analysisVersion: string | null;
  readonly versions: readonly AnalysisVersion[];
  readonly score: PracticeScore | null;
  readonly reason: MissingReason | null;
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

export function prefilledVersion(search: URLSearchParams): string | null | undefined {
  const versions = search.getAll("analysisVersion");
  if (versions.length === 0) return null;
  return versions.length === 1 && isUuid(versions[0]) ? versions[0] : undefined;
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
    (value.status === "unscored" || value.status === "scored") &&
    typeof value.originalAudioUrl === "string" &&
    (typeof value.referenceAudioUrl === "string" || value.referenceAudioUrl === null)
  );
}

function count(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

function finite(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function version(value: unknown): value is AnalysisVersion {
  return (
    object(value) &&
    isUuid(value.analysisVersion) &&
    isText(value.modelLabel) &&
    isUuid(value.algorithmVersion) &&
    isUuid(value.policyVersionId) &&
    isUuid(value.validationReportId) &&
    isUuid(value.professionalApprovalId) &&
    isUuid(value.analysisApprovalId) &&
    value.calculationVersion === "arithmetic_mean_per_recording" &&
    count(value.sampleCount) &&
    value.sampleCount > 0 &&
    isTimestamp(value.latestEvaluatedAt)
  );
}

function score(value: unknown): value is PracticeScore {
  return (
    object(value) &&
    isText(value.scaleLabel) &&
    finite(value.scaleMin) &&
    finite(value.scaleMax) &&
    value.scaleMax > value.scaleMin &&
    count(value.minimumSamples) &&
    value.minimumSamples > 0 &&
    (value.value === null
      ? value.reason === "NO_RESULTS" || value.reason === "INSUFFICIENT_SAMPLES"
      : finite(value.value) &&
        value.value >= value.scaleMin &&
        value.value <= value.scaleMax &&
        value.reason === null)
  );
}

function phoneme(value: unknown): value is PhonemeMetric {
  if (
    !object(value) ||
    !isText(value.phoneme) ||
    !count(value.sampleCount) ||
    !count(value.minimumSamples) ||
    value.minimumSamples < 1
  )
    return false;
  if (value.sampleCount < value.minimumSamples)
    return (
      value.value === null &&
      value.needsPracticeCount === null &&
      value.reason === (value.sampleCount ? "INSUFFICIENT_SAMPLES" : "NO_RESULTS")
    );
  return (
    value.reason === null &&
    finite(value.value) &&
    value.value >= 0 &&
    value.value <= 1 &&
    count(value.needsPracticeCount) &&
    value.needsPracticeCount <= value.sampleCount &&
    Math.abs(value.value - value.needsPracticeCount / value.sampleCount) < 1e-9
  );
}

export function isAnalysis(value: unknown): value is Analysis {
  if (
    !object(value) ||
    !isUuid(value.childId) ||
    !isDay(value.today) ||
    !isPeriod(value.period) ||
    !isTimestamp(value.updatedAt) ||
    !isList(value.phonemes, phoneme) ||
    new Set(value.phonemes.map((item) => item.phoneme)).size !== value.phonemes.length ||
    !Array.isArray(value.errors) ||
    value.errors.length !== 0 ||
    value.errorReason !== "ERROR_TYPES_UNAVAILABLE" ||
    !count(value.sampleCount) ||
    value.confidence !== null ||
    !isList(value.versions, version) ||
    !uniqueIds(value.versions.map((item) => item.analysisVersion)) ||
    !isList(value.examples, isExample) ||
    !uniqueIds(value.examples.map((example) => example.attemptId))
  )
    return false;
  if (value.analysisVersion === null) {
    return (
      value.algorithmVersion === null &&
      value.score === null &&
      value.sampleCount === 0 &&
      value.phonemes.length === 0 &&
      (value.reason === "ASSESSMENT_UNAVAILABLE" ||
        value.reason === "NO_RESULTS" ||
        value.reason === "INCOMPARABLE_VERSIONS")
    );
  }
  const expected = value.analysisVersion;
  const selected = isUuid(expected)
    ? value.versions.find((item) => sameId(item.analysisVersion, expected))
    : undefined;
  return (
    !!selected &&
    isUuid(value.algorithmVersion) &&
    sameId(value.algorithmVersion, selected.algorithmVersion) &&
    value.sampleCount === selected.sampleCount &&
    score(value.score) &&
    value.reason === value.score.reason &&
    (value.score.value !== null
      ? value.sampleCount >= value.score.minimumSamples
      : value.sampleCount < value.score.minimumSamples) &&
    value.phonemes.every((item) => item.sampleCount <= selected.sampleCount)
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
