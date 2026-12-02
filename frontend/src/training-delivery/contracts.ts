import {
  isPositiveInteger,
  isRevision,
  isText,
  isTimestamp,
  isUuid,
  nullable,
} from "../grants/api/primitives.ts";
import { isDay, object } from "../plans/contracts.ts";

export const taskStatusLabels = {
  scheduled: "已安排",
  in_progress: "进行中",
  completed: "已完成",
  withdrawn: "已撤回",
  expired: "已过期",
} as const;

type TaskStatus = keyof typeof taskStatusLabels;

export interface TaskInstance {
  readonly taskInstanceId: string;
  readonly childId: string;
  readonly planVersionId: string;
  readonly planTaskId: string;
  readonly deliveryId: string;
  readonly scheduledDate: string;
  readonly status: TaskStatus;
  readonly completionEventId: string | null;
  readonly name: string;
  readonly contentVersionId: string;
  readonly minutesPerDay: number;
  readonly completionPolicyId: string;
  readonly revision: number;
}

export interface Notification {
  readonly notificationId: string;
  readonly recipientId: string;
  readonly eventId: string;
  readonly eventType: string;
  readonly childId: string | null;
  readonly resourceId: string;
  readonly resourceVersion: number | null;
  readonly readAt: string | null;
  readonly createdAt: string;
}

export type MarkReadSelection =
  { readonly ids: readonly string[] } | { readonly allBefore: string };

export function isTaskInstance(value: unknown): value is TaskInstance {
  return (
    object(value) &&
    isUuid(value.taskInstanceId) &&
    isUuid(value.childId) &&
    isUuid(value.planVersionId) &&
    isUuid(value.planTaskId) &&
    isUuid(value.deliveryId) &&
    isDay(value.scheduledDate) &&
    typeof value.status === "string" &&
    Object.hasOwn(taskStatusLabels, value.status) &&
    nullable(value.completionEventId, isUuid) &&
    isText(value.name) &&
    isUuid(value.contentVersionId) &&
    isPositiveInteger(value.minutesPerDay) &&
    value.minutesPerDay <= 60 &&
    isUuid(value.completionPolicyId) &&
    isRevision(value.revision)
  );
}

export function isNotification(value: unknown): value is Notification {
  return (
    object(value) &&
    isUuid(value.notificationId) &&
    isUuid(value.recipientId) &&
    isUuid(value.eventId) &&
    isText(value.eventType) &&
    nullable(value.childId, isUuid) &&
    isUuid(value.resourceId) &&
    nullable(value.resourceVersion, isRevision) &&
    nullable(value.readAt, isTimestamp) &&
    isTimestamp(value.createdAt)
  );
}
