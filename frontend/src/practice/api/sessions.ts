import {
  isList,
  isRevision,
  isTimestamp,
  isUuid,
  nullable,
  sameId,
  uniqueIds,
} from "../../grants/api/primitives.ts";
import { object } from "../../plans/contracts.ts";
import { PracticeError, request } from "./transport.ts";

const root = "/training-sessions";

export interface ActiveInterval {
  readonly startMs: number;
  readonly endMs: number;
}

export interface SessionInput {
  readonly childId: string;
  readonly taskInstanceId: string | null;
  readonly contentVersionId: string;
}

export interface TrainingBinding extends SessionInput {
  readonly trainingSessionId: string;
}

export interface TrainingSession extends TrainingBinding {
  readonly startedAt: string;
  readonly practiceDeadlineAt?: string | null;
  readonly activeIntervals: readonly ActiveInterval[];
  readonly effectiveDurationMs: number;
  readonly status: "active" | "completed" | "cancelled";
  readonly endedAt: string | null;
  readonly revision: number;
}

export interface AttemptBinding {
  readonly trainingSessionId: string;
  readonly itemId: string;
  readonly attemptId: string;
}

export interface AttemptInput extends Omit<AttemptBinding, "trainingSessionId"> {
  readonly recordingId: string | null;
  readonly failedRecordingJobId?: string;
  readonly answer?: string;
  readonly wordBlockIds?: readonly string[];
  readonly action: "record" | "skip";
  readonly activeIntervals: readonly ActiveInterval[];
}

export interface PendingAttempt {
  readonly sessionId: string;
  readonly trainingSessionId: string;
  readonly input: AttemptInput;
  readonly nextItemId?: string;
}

export const attemptLabels = {
  valid: "练习有效",
  unscored: "已提交 · 未评分",
  invalid: "无有效录音",
  skipped: "已跳过",
} as const;

export interface TrainingAttempt extends AttemptBinding, SessionInput {
  readonly recordingId: string | null;
  readonly failedRecordingJobId?: string | null;
  readonly answer?: string;
  readonly wordBlockIds?: readonly string[];
  readonly score: null;
  readonly scoreVersion: null;
  readonly status: keyof typeof attemptLabels;
  readonly reasons: readonly string[];
  readonly activeIntervals: readonly ActiveInterval[];
  readonly scoringJobId: null;
}

function interval(value: unknown): value is ActiveInterval {
  return (
    object(value) &&
    isRevision(value.startMs) &&
    isRevision(value.endMs) &&
    value.startMs < value.endMs
  );
}

function session(value: unknown): value is TrainingSession {
  return (
    object(value) &&
    isUuid(value.trainingSessionId) &&
    isUuid(value.childId) &&
    nullable(value.taskInstanceId, isUuid) &&
    isUuid(value.contentVersionId) &&
    isTimestamp(value.startedAt) &&
    (value.practiceDeadlineAt === undefined || nullable(value.practiceDeadlineAt, isTimestamp)) &&
    isList(value.activeIntervals, interval) &&
    isRevision(value.effectiveDurationMs) &&
    ((value.status === "active" && value.endedAt === null) ||
      (value.status === "completed" && isTimestamp(value.endedAt)) ||
      (value.status === "cancelled" && nullable(value.endedAt, isTimestamp))) &&
    isRevision(value.revision)
  );
}

interface ScenarioHistory {
  readonly session: TrainingSession;
  readonly title: string | null;
}

function isScenarioHistory(value: unknown): value is ScenarioHistory {
  return (
    object(value) &&
    session(value.session) &&
    (value.session.status === "active" || value.session.status === "completed") &&
    (value.title === null || (typeof value.title === "string" && !!value.title.trim()))
  );
}

export async function readScenarioHistory(
  childId: string,
  after: string | null,
  signal: AbortSignal,
) {
  const query = after ? `?${new URLSearchParams({ after })}` : "";
  const page = await request(
    `/children/${childId}/scenario-sessions${query}`,
    200,
    (value) => isList(value, isScenarioHistory),
    signal,
  );
  if (
    page.data.some(({ session }) => !sameId(session.childId, childId)) ||
    !uniqueIds(page.data.map(({ session }) => session.trainingSessionId)) ||
    (page.cursor !== null && (!isUuid(page.cursor) || page.cursor === after))
  ) {
    throw new PracticeError("情景练习记录与当前儿童不一致。");
  }
  return page;
}

function attempt(value: unknown): value is TrainingAttempt {
  return (
    object(value) &&
    isUuid(value.attemptId) &&
    isUuid(value.trainingSessionId) &&
    isUuid(value.childId) &&
    nullable(value.taskInstanceId, isUuid) &&
    isUuid(value.contentVersionId) &&
    isUuid(value.itemId) &&
    nullable(value.recordingId, isUuid) &&
    (value.failedRecordingJobId === undefined || nullable(value.failedRecordingJobId, isUuid)) &&
    (value.answer === undefined ||
      (typeof value.answer === "string" &&
        value.answer.trim().length > 0 &&
        [...value.answer].length <= 2000 &&
        value.status === "unscored")) &&
    (value.wordBlockIds === undefined ||
      (typeof value.answer === "string" &&
        isList(value.wordBlockIds, isUuid) &&
        value.wordBlockIds.length > 0 &&
        value.wordBlockIds.length <= 2000 &&
        uniqueIds(value.wordBlockIds))) &&
    value.score === null &&
    value.scoreVersion === null &&
    value.scoringJobId === null &&
    (value.status === "valid" ||
      value.status === "unscored" ||
      value.status === "invalid" ||
      value.status === "skipped") &&
    Array.isArray(value.reasons) &&
    value.reasons.every((reason: unknown) => typeof reason === "string") &&
    isList(value.activeIntervals, interval)
  );
}

function sameOptionalId(left: string | null, right: string | null): boolean {
  return left === null || right === null ? left === right : sameId(left, right);
}

export function matchesSession(left: SessionInput, right: SessionInput): boolean {
  return (
    sameId(left.childId, right.childId) &&
    sameId(left.contentVersionId, right.contentVersionId) &&
    sameOptionalId(left.taskInstanceId, right.taskInstanceId)
  );
}

export function matchesAttempt(value: TrainingAttempt, input: AttemptInput): boolean {
  if (
    !sameId(value.attemptId, input.attemptId) ||
    !sameId(value.itemId, input.itemId) ||
    !sameOptionalId(value.recordingId, input.recordingId)
  )
    return false;
  if (
    value.failedRecordingJobId !== undefined &&
    !sameOptionalId(value.failedRecordingJobId, input.failedRecordingJobId ?? null)
  )
    return false;
  if (input.failedRecordingJobId && !value.reasons.includes("RECORDING_PROCESSING_FAILED"))
    return false;
  const expected = input.wordBlockIds;
  if (expected !== undefined) {
    const received = value.wordBlockIds;
    return (
      value.status === "unscored" &&
      received !== undefined &&
      received.length === expected.length &&
      received.every((id, index) => sameId(id, expected[index] ?? ""))
    );
  }
  if (value.wordBlockIds !== undefined) return false;
  if (input.answer !== undefined)
    return value.status === "unscored" && value.answer === input.answer.trim().normalize("NFC");
  if (value.answer !== undefined) return false;
  if (input.action === "skip") return value.status === "skipped";
  return input.recordingId === null ? value.status === "invalid" : value.status !== "skipped";
}

function belongs(value: TrainingAttempt, target: TrainingBinding): boolean {
  return sameId(value.trainingSessionId, target.trainingSessionId) && matchesSession(value, target);
}

export async function startSession(
  body: SessionInput,
  csrf: string,
  key: string,
  signal: AbortSignal,
) {
  const reply = await request(root, 201, session, signal, { body, csrf, key });
  if (!matchesSession(reply.data, body))
    throw new PracticeError("收到的练习会话与当前任务不一致。");
  return reply;
}

export async function readSession(trainingSessionId: string, signal: AbortSignal) {
  const reply = await request(`${root}/${trainingSessionId}`, 200, session, signal);
  if (!sameId(reply.data.trainingSessionId, trainingSessionId))
    throw new PracticeError("收到的练习会话与请求不一致。");
  return reply;
}

export async function readAttempts(target: TrainingBinding, signal: AbortSignal) {
  const path = `${root}/${target.trainingSessionId}/attempts`;
  const { data } = await request(path, 200, (value) => isList(value, attempt), signal);
  if (
    !uniqueIds(data.map((entry) => entry.attemptId)) ||
    data.some((entry) => !belongs(entry, target))
  )
    throw new PracticeError("练习记录与当前儿童、任务或会话不一致。");
  return data;
}

export async function writeAttempt(
  target: TrainingSession,
  body: AttemptInput,
  csrf: string,
  signal: AbortSignal,
) {
  const path = `${root}/${target.trainingSessionId}/attempts`;
  const { data } = await request(path, 202, attempt, signal, { body, csrf, key: body.attemptId });
  if (!belongs(data, target) || !matchesAttempt(data, body))
    throw new PracticeError("练习回执与本次提交不一致，请核对后重试。");
  return data;
}
