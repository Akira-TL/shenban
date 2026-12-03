import {
  isRevision,
  isTimestamp,
  isUuid,
  noLaterThan,
  nullable,
  sameId,
} from "../../grants/api/primitives.ts";
import { object } from "../../plans/contracts.ts";
import { isTrainingRewardStatus, type TrainingRewardStatus } from "../../rewards/models.ts";
import { matchesSession } from "../api/sessions.ts";
import type { readSession, TrainingBinding } from "../api/sessions.ts";
import { boundChild, PracticeError, request } from "../api/transport.ts";
import type { ChildBinding } from "../api/transport.ts";

export interface CompletionCommand {
  readonly operationId: string;
  readonly expectedRevision: number;
  readonly endedAt: string;
}

interface CompletionSummary {
  readonly effectiveDurationMs: number;
  readonly completedItemCount: number;
  readonly requiredItemCount: number;
  readonly skippedItemCount: number;
  readonly consecutiveTrainingDays: number;
  readonly completedOn: string;
}

export interface CompletionReceipt extends TrainingBinding {
  readonly completionEventId: string;
  readonly taskStatus: "completed" | null;
  readonly rewardStatus: TrainingRewardStatus;
  readonly endedAt: string;
  readonly summary: CompletionSummary;
}

export type SessionSnapshot = Awaited<ReturnType<typeof readSession>>;
export type CompletionScope = TrainingBinding & ChildBinding;

function summary(value: unknown): value is CompletionSummary {
  return (
    object(value) &&
    isRevision(value.effectiveDurationMs) &&
    isRevision(value.completedItemCount) &&
    isRevision(value.requiredItemCount) &&
    isRevision(value.skippedItemCount) &&
    isRevision(value.consecutiveTrainingDays) &&
    typeof value.completedOn === "string" &&
    /^\d{4}-\d{2}-\d{2}$/.test(value.completedOn) &&
    isTimestamp(`${value.completedOn}T00:00:00Z`)
  );
}

function receipt(value: unknown): value is CompletionReceipt {
  return (
    object(value) &&
    isUuid(value.completionEventId) &&
    isUuid(value.trainingSessionId) &&
    isUuid(value.childId) &&
    nullable(value.taskInstanceId, isUuid) &&
    isUuid(value.contentVersionId) &&
    value.taskStatus === (value.taskInstanceId === null ? null : "completed") &&
    isTrainingRewardStatus(value.rewardStatus) &&
    isTimestamp(value.endedAt) &&
    summary(value.summary)
  );
}

function path(trainingSessionId: string): string {
  return `/training-sessions/${trainingSessionId}`;
}

export function completionCommand(snapshot: SessionSnapshot): CompletionCommand {
  const { data, serverTime, observedAt } = snapshot;
  if (data.status !== "active" || !serverTime || !noLaterThan(data.startedAt, serverTime))
    throw new PracticeError("暂时无法核对本次训练的时间，请重新加载。");
  if (typeof crypto.randomUUID !== "function")
    throw new PracticeError("当前浏览器无法安全生成操作编号，请使用安全连接重新打开。");
  const elapsed = Math.ceil(Math.max(0, performance.now() - observedAt));
  const time = Date.parse(serverTime) + elapsed;
  const endedAt = new Date(time).toISOString();
  return {
    operationId: crypto.randomUUID(),
    expectedRevision: data.revision,
    endedAt: noLaterThan(data.startedAt, endedAt) ? endedAt : new Date(time + 1).toISOString(),
  };
}

export async function readCompletion(
  trainingSessionId: string,
  child: ChildBinding,
  signal: AbortSignal,
): Promise<CompletionReceipt | null> {
  const result = await request(`${path(trainingSessionId)}/completion`, 200, receipt, signal).catch(
    (error: unknown) => {
      if (error instanceof PracticeError && error.status === 404) return null;
      throw error;
    },
  );
  if (!result) return null;
  const data = result.data;
  if (!sameId(data.childId, child.childId) || !sameId(data.trainingSessionId, trainingSessionId))
    throw new PracticeError("训练完成记录与当前儿童或会话不一致。", 403);
  await boundChild(signal, child);
  return data;
}

export async function sendCompletion(
  scope: CompletionScope,
  body: CompletionCommand,
  signal: AbortSignal,
): Promise<CompletionReceipt> {
  const { meta } = await boundChild(signal, scope);
  const { data } = await request(
    `${path(scope.trainingSessionId)}/complete`,
    200,
    receipt,
    signal,
    {
      body,
      csrf: meta.csrfToken,
      key: body.operationId,
    },
  );
  if (!sameId(data.trainingSessionId, scope.trainingSessionId) || !matchesSession(data, scope))
    throw new PracticeError("暂时无法核对本次训练的完成回执。", 403);
  await boundChild(signal, scope);
  return data;
}
