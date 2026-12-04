import { isErrorResponse } from "../account/contracts.ts";
import { isTimestamp, isUuid, sameId } from "../grants/api/primitives.ts";
import { confirmGuardian, type GuardianSession } from "../parent-overview/access.ts";
import { periodFor, samePeriod, type Period } from "../parent-overview/contracts.ts";
import { confirmTrendAccess, readTrends, TrendsError } from "../parent-trends/api.ts";
import type { Trends } from "../parent-trends/contracts.ts";
import { customQuery } from "../parent-trends/dates.ts";
import { object } from "../plans/contracts.ts";
import {
  authorizedExamples,
  isAnalysis,
  isOriginalAudio,
  isReferenceAudio,
  type Analysis,
  type AnalysisDates,
  type AnalysisExample,
} from "./contracts.ts";

export type AudioClip =
  | { readonly kind: "original"; readonly path: string }
  | { readonly kind: "reference"; readonly path: string; readonly contentVersionId: string };

export interface AnalysisAudioScope extends Pick<
  Analysis,
  "childId" | "period" | "analysisVersion"
> {
  readonly session: GuardianSession;
}

export interface SyntheticClip extends Pick<
  AnalysisExample,
  "attemptId" | "itemId" | "contentVersionId"
> {
  readonly kind: "synthetic";
  readonly text: string;
  readonly scope: AnalysisAudioScope;
}

export type ExampleClip = AudioClip | SyntheticClip;

export const audioLabels = {
  original: "练习原音",
  reference: "题目示范",
  synthetic: "合成参考音",
} as const;

export class AnalysisError extends Error {
  readonly status: number;
  readonly code: string | undefined;

  constructor(status = 0, code?: string) {
    super("暂时无法读取音节分析资料。");
    this.status = status;
    this.code = code;
  }
}

export function accessDenied(status: number): boolean {
  return status === 403 || status === 404 || status === 410;
}

function discard(response: Response): void {
  void response.body?.cancel().catch(() => {});
}

async function get(path: string, accept: string, signal: AbortSignal): Promise<Response> {
  let response: Response;
  try {
    signal.throwIfAborted();
    response = await fetch(path, {
      signal,
      credentials: "same-origin",
      mode: "same-origin",
      cache: "no-store",
      redirect: "error",
      headers: { Accept: accept },
    });
  } catch {
    signal.throwIfAborted();
    throw new AnalysisError();
  }
  if (signal.aborted || response.redirected || response.status !== 200) {
    const code: unknown =
      !signal.aborted && !response.redirected && mediaType(response) === "application/json"
        ? await response.json().catch(() => null)
        : null;
    discard(response);
    signal.throwIfAborted();
    throw new AnalysisError(response.status, isErrorResponse(code) ? code.error.code : undefined);
  }
  return response;
}

function mediaType(response: Response): string | undefined {
  return response.headers.get("Content-Type")?.split(";")[0]?.trim().toLowerCase();
}

export async function readAnalysis(
  childId: string,
  dates: AnalysisDates | null,
  signal: AbortSignal,
  version: string | null = null,
): Promise<Analysis> {
  if (!isUuid(childId) || (version !== null && !isUuid(version))) throw new AnalysisError();
  const params = new URLSearchParams(dates ? { start: dates.start, end: dates.end } : {});
  if (version !== null) params.set("analysisVersion", version);
  const query = params.size ? `?${params}` : "";
  const request = AbortSignal.any([signal, AbortSignal.timeout(15_000)]);
  const path = `/api/v1/children/${childId}/analysis${query}`;
  const response = await get(path, "application/json", request);
  if (mediaType(response) !== "application/json") {
    discard(response);
    throw new AnalysisError();
  }
  const value: unknown = await response.json().catch(() => null);
  request.throwIfAborted();
  const requestId = response.headers.get("X-Request-ID");
  if (
    !object(value) ||
    !object(value.meta) ||
    !isUuid(value.meta.requestId) ||
    (requestId !== null && requestId !== value.meta.requestId) ||
    !isTimestamp(value.meta.serverTime) ||
    !isAnalysis(value.data) ||
    !sameId(value.data.childId, childId)
  ) {
    throw new AnalysisError();
  }
  const data = value.data;
  const expected = dates ?? periodFor(7, data.today, data.period.timezone);
  if (
    data.period.start !== expected.start ||
    data.period.end !== expected.end ||
    (version !== null && (data.analysisVersion === null || !sameId(data.analysisVersion, version)))
  ) {
    throw new AnalysisError();
  }
  return { ...data, examples: authorizedExamples(data) };
}

export async function readAnalysisTrends(
  session: GuardianSession,
  childId: string,
  period: Period,
  signal: AbortSignal,
): Promise<Trends | null> {
  if (!session.childIds.includes(childId.toLowerCase())) throw new TrendsError(403);
  const current = await confirmGuardian(session, signal);
  const query = customQuery({ kind: "custom", start: period.start, end: period.end });
  const data = await readTrends(childId, signal, query, [
    "pronunciationClarity",
    "expressionAbility",
  ]);
  if (
    !samePeriod(data.period, period) ||
    data.series.some((point) => point.value !== null && !point.assessmentSource)
  )
    throw new TrendsError();

  await confirmTrendAccess(current, childId, signal);
  return data.series.some((point) => point.value !== null) ? data : null;
}

export async function readSyntheticReference(
  clip: SyntheticClip,
  signal: AbortSignal,
): Promise<string> {
  const { childId, period, analysisVersion, session } = clip.scope;
  const current = await confirmGuardian(session, signal);
  const report = await readAnalysis(childId, period, signal, analysisVersion);
  await confirmGuardian(current, signal);
  if (
    !samePeriod(report.period, period) ||
    report.analysisVersion?.toLowerCase() !== analysisVersion?.toLowerCase()
  ) {
    throw new AnalysisError(410);
  }
  const example = report.examples.find(
    (candidate) =>
      candidate.originalAudioUrl === null &&
      sameId(candidate.attemptId, clip.attemptId) &&
      sameId(candidate.itemId, clip.itemId) &&
      sameId(candidate.contentVersionId, clip.contentVersionId) &&
      candidate.syntheticReferenceText === clip.text,
  );
  if (!example?.syntheticReferenceText) throw new AnalysisError(410);
  return example.syntheticReferenceText;
}

export async function readAudio(clip: AudioClip, signal: AbortSignal): Promise<Blob> {
  const safe =
    clip.kind === "original"
      ? isOriginalAudio(clip.path)
      : isReferenceAudio(clip.path, clip.contentVersionId);
  if (!safe) throw new AnalysisError();
  const request = AbortSignal.any([signal, AbortSignal.timeout(25_000)]);
  const response = await get(clip.path, "audio/*", request);
  if (!mediaType(response)?.startsWith("audio/")) {
    discard(response);
    throw new AnalysisError();
  }
  const blob = await response.blob();
  request.throwIfAborted();
  if (!blob.size) throw new AnalysisError();
  return blob;
}
