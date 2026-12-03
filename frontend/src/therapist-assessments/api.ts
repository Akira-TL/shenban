import { sameId } from "../grants/api/primitives.ts";
import { PlanError, request } from "../plans/api.ts";
import {
  isAnswerSaved,
  isAssessment,
  isAssessmentCompleted,
  isAssessmentDetail,
  isScaleOption,
  sameNullableId,
  transitionStatuses,
} from "./contracts.ts";
import type {
  AnswerInput,
  AnswerSaved,
  Assessment,
  AssessmentCompleted,
  AssessmentDetail,
  AssessmentStatus,
  CreateAssessment,
  ScaleOption,
  Scope,
  Transition,
} from "./contracts.ts";

const endpoint = "/assessments";

interface AssessmentPage {
  readonly assessments: readonly Assessment[];
  readonly nextCursor: string | null;
}

export interface AssessmentWrite {
  readonly csrfToken: string;
  readonly operationId: string;
}

function taskPath(assessmentId: string): string {
  return `${endpoint}/${encodeURIComponent(assessmentId)}`;
}

function matchesScope(assessment: Assessment, scope: Scope): boolean {
  return sameId(assessment.orgId, scope.orgId) && sameId(assessment.childId, scope.childId);
}

function invalidResponse(): PlanError {
  return new PlanError("评估回执与当前任务不一致或不完整，请重新核对。");
}

export async function listAssessments(
  scope: Scope,
  status: AssessmentStatus | null,
  cursor: string | null,
  signal: AbortSignal,
): Promise<AssessmentPage> {
  signal.throwIfAborted();
  const query = new URLSearchParams({ childId: scope.childId, limit: "20" });
  if (status !== null) query.set("status", status);
  if (cursor !== null) query.set("cursor", cursor);
  const reply = await request(`${endpoint}?${query}`, scope.orgId, signal);
  signal.throwIfAborted();
  if (
    !Array.isArray(reply.data) ||
    !reply.data.every(
      (item: unknown): item is Assessment =>
        isAssessment(item) &&
        matchesScope(item, scope) &&
        (status === null || item.status === status),
    )
  )
    throw invalidResponse();
  return { assessments: reply.data, nextCursor: reply.meta.nextCursor };
}

export async function listScales(
  scope: Scope,
  signal: AbortSignal,
): Promise<readonly ScaleOption[]> {
  signal.throwIfAborted();
  const query = new URLSearchParams({ childId: scope.childId });
  const reply = await request(`${endpoint}/scales?${query}`, scope.orgId, signal);
  signal.throwIfAborted();
  if (!Array.isArray(reply.data) || !reply.data.every(isScaleOption) || reply.meta.hasMore)
    throw invalidResponse();
  return reply.data;
}

export async function readAssessment(
  scope: Scope,
  assessmentId: string,
  signal: AbortSignal,
): Promise<AssessmentDetail> {
  signal.throwIfAborted();
  const reply = await request(taskPath(assessmentId), scope.orgId, signal);
  signal.throwIfAborted();
  if (
    !isAssessmentDetail(reply.data) ||
    !matchesScope(reply.data.assessment, scope) ||
    !sameId(reply.data.assessment.assessmentId, assessmentId) ||
    reply.meta.hasMore ||
    (reply.meta.revision != null && reply.meta.revision !== reply.data.assessment.revision)
  )
    throw invalidResponse();
  return { ...reply.data, scoring: reply.data.scoring ?? null };
}

type WritePayload = (CreateAssessment & Pick<Scope, "childId">) | Transition | AnswerInput;

async function submitWrite(
  scope: Scope,
  path: string,
  method: "POST" | "PUT",
  payload: WritePayload,
  receipt: AssessmentWrite,
  signal: AbortSignal,
  status = 200,
) {
  signal.throwIfAborted();
  const reply = await request(
    path,
    scope.orgId,
    signal,
    {
      method,
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": receipt.csrfToken,
        "Idempotency-Key": receipt.operationId,
      },
      body: JSON.stringify(payload),
    },
    status,
  );
  signal.throwIfAborted();
  if (reply.meta.operationId !== receipt.operationId || reply.meta.hasMore) {
    throw invalidResponse();
  }
  return reply;
}

async function write(
  scope: Scope,
  path: string,
  payload: (CreateAssessment & Pick<Scope, "childId">) | Transition,
  receipt: AssessmentWrite,
  status: number,
  signal: AbortSignal,
): Promise<Assessment> {
  const reply = await submitWrite(scope, path, "POST", payload, receipt, signal, status);
  if (
    !isAssessment(reply.data) ||
    !matchesScope(reply.data, scope) ||
    reply.meta.revision !== reply.data.revision
  )
    throw invalidResponse();
  return reply.data;
}

export async function createAssessment(
  scope: Scope,
  input: CreateAssessment,
  receipt: AssessmentWrite,
  signal: AbortSignal,
): Promise<Assessment> {
  const body = {
    childId: scope.childId,
    type: input.type,
    scaleVersionId: input.scaleVersionId,
    reason: input.reason,
  };
  const task = await write(scope, endpoint, body, receipt, 201, signal);
  if (
    task.status !== "pending" ||
    task.type !== input.type ||
    !sameId(task.scaleVersionId, input.scaleVersionId)
  )
    throw invalidResponse();
  return task;
}

export async function transitionAssessment(
  assessment: Assessment,
  input: Transition,
  receipt: AssessmentWrite,
  signal: AbortSignal,
): Promise<Assessment> {
  const path = `${taskPath(assessment.assessmentId)}/transition`;
  const task = await write(assessment, path, input, receipt, 200, signal);
  if (
    !sameId(task.assessmentId, assessment.assessmentId) ||
    !sameId(task.scaleVersionId, assessment.scaleVersionId) ||
    task.type !== assessment.type ||
    task.scaleKind !== assessment.scaleKind ||
    task.status !== transitionStatuses[input.action] ||
    task.revision <= input.expectedRevision
  )
    throw invalidResponse();
  return task;
}

function matchesAnswer(
  { answer }: AnswerSaved,
  detail: AssessmentDetail,
  questionId: string,
  input: AnswerInput,
): boolean {
  const previous = detail.answers.find((entry) => sameId(entry.questionId, questionId));
  const observation = input.observation?.trim().normalize("NFC") ?? previous?.observation ?? "";
  const score = input.score === undefined ? (previous?.score ?? null) : input.score;
  const recordingId =
    input.recordingId === undefined ? (previous?.recordingId ?? null) : input.recordingId;
  if (answer === null) return !observation && score === null && recordingId === null;
  return (
    sameId(answer.assessmentId, detail.assessment.assessmentId) &&
    sameId(answer.questionId, questionId) &&
    answer.observation === observation &&
    answer.score === score &&
    sameNullableId(answer.recordingId, recordingId)
  );
}

export async function writeAssessmentAnswer(
  detail: AssessmentDetail,
  questionId: string,
  input: AnswerInput,
  receipt: AssessmentWrite,
  signal: AbortSignal,
): Promise<AnswerSaved> {
  const { assessment: task, scaleSnapshot } = detail;
  const questions = scaleSnapshot?.questions ?? [];
  const questionIndex = questions.findIndex((question) => sameId(question.questionId, questionId));
  if (questionIndex < 0 || (input.advance && !sameNullableId(task.cursor, questionId))) {
    throw new PlanError("请先核对当前评估题目。", 409, "STATE_TRANSITION_INVALID");
  }
  const cursor = input.advance ? (questions[questionIndex + 1]?.questionId ?? null) : task.cursor;
  const path = `${taskPath(task.assessmentId)}/answers/${encodeURIComponent(questionId)}`;
  const { data, meta } = await submitWrite(task, path, "PUT", input, receipt, signal);
  if (
    !isAnswerSaved(data) ||
    data.assessmentRevision <= input.expectedRevision ||
    meta.revision !== data.assessmentRevision ||
    !sameNullableId(data.cursor, cursor) ||
    !matchesAnswer(data, detail, questionId, input)
  )
    throw invalidResponse();
  return data;
}

export async function completeAssessment(
  task: Assessment,
  receipt: AssessmentWrite,
  signal: AbortSignal,
): Promise<AssessmentCompleted> {
  const path = `${taskPath(task.assessmentId)}/complete`;
  const input = { expectedRevision: task.revision };
  const { data, meta } = await submitWrite(task, path, "POST", input, receipt, signal);
  if (
    !isAssessmentCompleted(data) ||
    data.assessmentRevision <= input.expectedRevision ||
    meta.revision !== data.assessmentRevision ||
    (task.scaleKind === "demonstration" && data.reportDraftId !== null)
  )
    throw invalidResponse();
  return data;
}
