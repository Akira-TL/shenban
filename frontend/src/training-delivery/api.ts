import {
  isCursor,
  isList,
  isRevision,
  isTimestamp,
  isUuid,
  sameId,
  uniqueIds,
} from "../grants/api/primitives.ts";
import { object } from "../plans/contracts.ts";
import { isNotification, isTaskInstance } from "./contracts.ts";
import type { MarkReadSelection, Notification, TaskInstance } from "./contracts.ts";

export class DeliveryError extends Error {
  constructor(readonly status: number) {
    super("训练送达服务请求失败");
    this.name = "DeliveryError";
  }
}

interface Reply {
  readonly data: unknown;
  readonly cursor: string | null;
  readonly asOf: string | null;
  readonly checkpoint: string | null;
  readonly allow: string | null;
}

interface NotificationPage {
  readonly notifications: readonly Notification[];
  readonly cursor: string | null;
  readonly asOf: string | null;
  readonly canMarkRead: boolean;
  readonly checkpoint: string | null;
}

function isCheckpoint(value: unknown): value is string {
  return typeof value === "string" && /^[a-f0-9]{64}$/.test(value);
}

async function request(path: string, signal: AbortSignal, options?: RequestInit): Promise<Reply> {
  const headers = new Headers(options?.headers);
  headers.set("Accept", "application/json");
  const response = await fetch(`/api/v1${path}`, {
    ...options,
    headers,
    credentials: "same-origin",
    mode: "same-origin",
    redirect: "error",
    cache: "no-store",
    signal: AbortSignal.any([signal, AbortSignal.timeout(15000)]),
  });
  if (!response.ok) throw new DeliveryError(response.status);
  const reply: unknown = await response.json();
  if (
    !object(reply) ||
    !("data" in reply) ||
    !object(reply.meta) ||
    !isUuid(reply.meta.requestId) ||
    !isTimestamp(reply.meta.serverTime) ||
    response.headers.get("X-Request-ID") !== reply.meta.requestId
  ) {
    throw new DeliveryError(0);
  }
  const cursor = reply.meta.nextCursor ?? null;
  if (
    (cursor !== null && !isCursor(cursor)) ||
    (reply.meta.hasMore !== undefined && reply.meta.hasMore !== (cursor !== null))
  ) {
    throw new DeliveryError(0);
  }
  return {
    data: reply.data,
    cursor,
    asOf: isTimestamp(reply.meta.asOf) ? reply.meta.asOf : null,
    checkpoint: isCheckpoint(reply.meta.checkpoint) ? reply.meta.checkpoint : null,
    allow: response.headers.get("Allow"),
  };
}

export async function readTasks(
  childId: string,
  date: string,
  signal: AbortSignal,
): Promise<readonly TaskInstance[]> {
  const path = `/children/${encodeURIComponent(childId)}/task-instances`;
  const { data } = await request(`${path}?${new URLSearchParams({ date })}`, signal);
  if (
    !isList(data, isTaskInstance) ||
    data.some((task) => !sameId(task.childId, childId) || task.scheduledDate !== date) ||
    !uniqueIds(data.map((task) => task.taskInstanceId))
  ) {
    throw new DeliveryError(0);
  }
  return data;
}

export async function acknowledgeDelivery(
  task: TaskInstance,
  csrfToken: string,
  signal: AbortSignal,
): Promise<void> {
  const path = `/plan-deliveries/${encodeURIComponent(task.deliveryId)}/acknowledge`;
  const { data } = await request(path, signal, {
    method: "POST",
    headers: { "X-CSRF-Token": csrfToken },
  });
  if (
    !object(data) ||
    !isUuid(data.deliveryId) ||
    !sameId(data.deliveryId, task.deliveryId) ||
    !isUuid(data.childId) ||
    !sameId(data.childId, task.childId) ||
    !isUuid(data.planVersionId) ||
    !sameId(data.planVersionId, task.planVersionId) ||
    data.state !== "acknowledged" ||
    !isTimestamp(data.acknowledgedAt)
  ) {
    throw new DeliveryError(0);
  }
}

export async function readNotifications(
  recipientId: string,
  cursor: string | null,
  signal: AbortSignal,
): Promise<NotificationPage> {
  const query = cursor === null ? "" : `?${new URLSearchParams({ cursor })}`;
  const page = await request(`/notifications${query}`, signal);
  const { data, allow, asOf } = page;
  if (!isList(data, isNotification) || !uniqueIds(data.map((notice) => notice.notificationId))) {
    throw new DeliveryError(0);
  }
  if (data.some((notice) => !sameId(notice.recipientId, recipientId))) throw new DeliveryError(403);
  return {
    notifications: data,
    cursor: page.cursor,
    asOf,
    checkpoint: page.checkpoint,
    canMarkRead:
      allow === null ? asOf !== null : allow.split(",").some((method) => method.trim() === "PATCH"),
  };
}

export async function readNotificationTarget(
  notice: Notification,
  signal: AbortSignal,
): Promise<Notification> {
  const path = `/notifications/${encodeURIComponent(notice.notificationId)}/target`;
  const query = new URLSearchParams({ eventId: notice.eventId });
  const { data } = await request(`${path}?${query}`, signal);
  if (!isNotification(data)) throw new DeliveryError(0);
  if (!sameId(data.recipientId, notice.recipientId)) throw new DeliveryError(403);
  if (
    !sameId(data.notificationId, notice.notificationId) ||
    !sameId(data.eventId, notice.eventId) ||
    data.eventType !== notice.eventType ||
    data.childId === null ||
    notice.childId === null ||
    !sameId(data.childId, notice.childId) ||
    !sameId(data.resourceId, notice.resourceId) ||
    data.resourceVersion !== notice.resourceVersion
  ) {
    throw new DeliveryError(404);
  }
  return data;
}

export async function readInboxCheckpoint(sessionId: string, signal: AbortSignal): Promise<string> {
  const { data } = await request("/notifications/checkpoint", signal);
  if (!object(data) || !isCheckpoint(data.checkpoint) || !isUuid(data.sessionId)) {
    throw new DeliveryError(0);
  }
  if (!sameId(data.sessionId, sessionId)) throw new DeliveryError(403);
  return data.checkpoint;
}

export async function markNotificationsRead(
  selection: MarkReadSelection,
  csrfToken: string,
  signal: AbortSignal,
): Promise<void> {
  const { data } = await request("/notifications", signal, {
    method: "PATCH",
    headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken },
    body: JSON.stringify({ ...selection, read: true }),
  });
  if (!object(data) || !isRevision(data.updatedCount)) throw new DeliveryError(0);
}
