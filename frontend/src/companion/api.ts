import {
  isList,
  isRevision,
  isTimestamp,
  isUuid,
  nullable,
  sameId,
  uniqueIds,
} from "../grants/api/primitives.ts";
import { isDay, object } from "../plans/contracts.ts";
import { request } from "../practice/api/transport.ts";
import { isTrainingRewardStatus, type TrainingRewardStatus } from "../rewards/models.ts";

interface CompletionSummary {
  readonly effectiveDurationMs: number;
  readonly completedItemCount: number;
  readonly requiredItemCount: number;
  readonly skippedItemCount: number;
  readonly consecutiveTrainingDays: number;
  readonly completedOn: string;
}

export interface TrainingCompletion {
  readonly completionEventId: string;
  readonly trainingSessionId: string;
  readonly childId: string;
  readonly taskInstanceId: string | null;
  readonly contentVersionId: string;
  readonly taskStatus: "completed" | null;
  readonly rewardStatus: TrainingRewardStatus;
  readonly endedAt: string;
  readonly summary: CompletionSummary;
}

export interface TrainingHistory {
  readonly childId: string;
  readonly localDate: string;
  readonly consecutiveTrainingDays: number;
  readonly completedToday: number;
  readonly completions: readonly TrainingCompletion[];
}

function isSummary(value: unknown): value is CompletionSummary {
  return (
    object(value) &&
    isRevision(value.effectiveDurationMs) &&
    isRevision(value.completedItemCount) &&
    isRevision(value.requiredItemCount) &&
    isRevision(value.skippedItemCount) &&
    isRevision(value.consecutiveTrainingDays) &&
    isDay(value.completedOn)
  );
}

function isCompletion(value: unknown): value is TrainingCompletion {
  return (
    object(value) &&
    isUuid(value.completionEventId) &&
    isUuid(value.trainingSessionId) &&
    isUuid(value.childId) &&
    nullable(value.taskInstanceId, isUuid) &&
    isUuid(value.contentVersionId) &&
    (value.taskStatus === "completed" || value.taskStatus === null) &&
    isTrainingRewardStatus(value.rewardStatus) &&
    isTimestamp(value.endedAt) &&
    isSummary(value.summary)
  );
}

function isHistory(value: unknown, childId: string): value is TrainingHistory {
  return (
    object(value) &&
    isUuid(value.childId) &&
    sameId(value.childId, childId) &&
    isDay(value.localDate) &&
    isRevision(value.consecutiveTrainingDays) &&
    isRevision(value.completedToday) &&
    isList(value.completions, isCompletion) &&
    value.completions.length <= 20 &&
    value.completions.every((completion) => sameId(completion.childId, childId)) &&
    uniqueIds(value.completions.map((completion) => completion.completionEventId))
  );
}

export async function readTrainingHistory(childId: string, signal: AbortSignal) {
  const { data } = await request(
    `/children/${encodeURIComponent(childId)}/training-completions`,
    200,
    (value): value is TrainingHistory => isHistory(value, childId),
    signal,
  );
  return data;
}
