import { isErrorResponse } from "../../account/contracts.ts";
import type { Membership } from "../../account/contracts.ts";
import {
  isCursor,
  isPositiveInteger,
  isTimestamp,
  isUuid,
  sameId,
} from "../../grants/api/primitives.ts";
import type { NotificationKey } from "../../parent-messages/client-receipt.ts";
import { object } from "../../plans/contracts.ts";

export const inspectAction = "notifications.dead_letters.read";
export const retryAction = "notifications.dead_letters.retry";
const collaborationRoles = new Set(["collaborator", "teacher", "therapist"]);

export function canOpenInbox(member: Membership): boolean {
  const { role, actions } = member;
  return (
    (collaborationRoles.has(role) &&
      actions.includes("collaboration.read") &&
      actions.includes("collaboration.write")) ||
    (role === "therapist" && (actions.includes("plan.read") || actions.includes("plan.write")))
  );
}

export interface Scope {
  readonly organization: string;
  readonly recipient: string;
  readonly session: string;
  readonly csrf: string;
  readonly signal: AbortSignal;
}

interface NoticeFields extends NotificationKey {
  readonly orgId: string;
  readonly recipientId: string;
  readonly resourceId: string;
  readonly resourceVersion: number;
  readonly createdAt: string;
  readonly deliveredAt: string;
  readonly receivedAt: string | null;
  readonly readAt: string | null;
}

export type Notice = NoticeFields &
  (
    | { readonly eventType: "collaboration.assigned" }
    | { readonly eventType: "plan.derived"; readonly childId: string }
  );

export interface DeadLetter {
  readonly eventId: string;
  readonly eventType: string;
  readonly resourceId: string;
  readonly resourceVersion: number;
  readonly attempts: number;
  readonly reasonCode: string;
  readonly deadAt: string;
  readonly revision: number;
}

interface Reply {
  readonly data: unknown;
  readonly cursor: string | null;
  readonly checkpoint: string | null;
  readonly asOf: string | null;
}

export class NotificationError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

function digest(value: unknown): value is string {
  return typeof value === "string" && /^[a-f0-9]{64}$/.test(value);
}

function isNotice(value: unknown): value is Notice {
  return (
    object(value) &&
    (value.eventType === "collaboration.assigned" ||
      (value.eventType === "plan.derived" && isUuid(value.childId))) &&
    isUuid(value.notificationId) &&
    isUuid(value.eventId) &&
    isUuid(value.orgId) &&
    isUuid(value.recipientId) &&
    isUuid(value.resourceId) &&
    isPositiveInteger(value.resourceVersion) &&
    isTimestamp(value.createdAt) &&
    isTimestamp(value.deliveredAt) &&
    (value.receivedAt === null || isTimestamp(value.receivedAt)) &&
    (value.readAt === null || isTimestamp(value.readAt))
  );
}

function isDeadLetter(value: unknown): value is DeadLetter {
  return (
    object(value) &&
    isUuid(value.eventId) &&
    typeof value.eventType === "string" &&
    isUuid(value.resourceId) &&
    isPositiveInteger(value.resourceVersion) &&
    isPositiveInteger(value.attempts) &&
    typeof value.reasonCode === "string" &&
    isTimestamp(value.deadAt) &&
    isPositiveInteger(value.revision)
  );
}

async function request(
  scope: Scope,
  path: string,
  method = "GET",
  body?: object,
  key?: string,
): Promise<Reply> {
  const headers = new Headers({
    Accept: "application/json",
    "X-Organization-ID": scope.organization,
  });
  if (method !== "GET") {
    headers.set("X-CSRF-Token", scope.csrf);
    headers.set("Content-Type", "application/json");
  }
  if (key) headers.set("Idempotency-Key", key);
  const response = await fetch("/api/v1" + path, {
    method,
    headers,
    ...(body ? { body: JSON.stringify(body) } : {}),
    cache: "no-store",
    credentials: "same-origin",
    mode: "same-origin",
    redirect: "error",
    signal: AbortSignal.any([scope.signal, AbortSignal.timeout(15000)]),
  });
  scope.signal.throwIfAborted();
  const raw: unknown = await response.json().catch(() => null);
  scope.signal.throwIfAborted();
  if (!response.ok) {
    throw new NotificationError(
      isErrorResponse(raw) ? raw.error.message : "暂时无法核对站内消息服务。",
      response.status,
    );
  }
  if (
    !object(raw) ||
    !object(raw.meta) ||
    !isUuid(raw.meta.requestId) ||
    response.headers.get("X-Request-ID") !== raw.meta.requestId
  ) {
    throw new NotificationError("站内消息服务的回执暂不可核对。", 0);
  }
  const cursor = raw.meta.nextCursor ?? null;
  if (cursor !== null && !isCursor(cursor)) throw new NotificationError("消息翻页位置无效。", 0);
  return {
    data: raw.data,
    cursor,
    checkpoint: digest(raw.meta.checkpoint) ? raw.meta.checkpoint : null,
    asOf: isTimestamp(raw.meta.asOf) ? raw.meta.asOf : null,
  };
}

function requireScope(scope: Scope, notice: Notice): void {
  if (!sameId(scope.organization, notice.orgId) || !sameId(scope.recipient, notice.recipientId)) {
    throw new NotificationError("当前收件范围已变化。", 403);
  }
}

export async function inbox(scope: Scope, cursor: string | null, unread: boolean) {
  const query = new URLSearchParams();
  if (cursor) query.set("cursor", cursor);
  if (unread) query.set("unreadOnly", "true");
  const result = await request(scope, "/notifications?" + query);
  if (!Array.isArray(result.data) || !result.data.every(isNotice)) {
    throw new NotificationError("消息回执格式无效。", 0);
  }
  for (const item of result.data) requireScope(scope, item);
  return {
    notices: result.data,
    cursor: result.cursor,
    checkpoint: result.checkpoint,
    asOf: result.asOf,
  };
}

export async function checkpoint(scope: Scope): Promise<string> {
  const { data } = await request(scope, "/notifications/collaboration/checkpoint");
  if (!object(data) || !isUuid(data.sessionId) || !digest(data.checkpoint)) {
    throw new NotificationError("无法核对消息同步位置。", 0);
  }
  if (!sameId(scope.session, data.sessionId)) throw new NotificationError("当前会话已变化。", 403);
  return data.checkpoint;
}

export async function markRead(
  scope: Scope,
  selection: { ids: readonly string[] } | { allBefore: string },
): Promise<void> {
  const { data } = await request(scope, "/notifications", "PATCH", {
    ...selection,
    read: true,
  });
  if (!object(data) || (data.updatedCount !== 0 && !isPositiveInteger(data.updatedCount))) {
    throw new NotificationError("已读状态尚未核对。", 0);
  }
}

export async function target(scope: Scope, notice: Notice): Promise<Notice> {
  requireScope(scope, notice);
  const query = new URLSearchParams({ eventId: notice.eventId });
  const path = `/notifications/collaboration/${notice.notificationId}/target?${query}`;
  const { data } = await request(scope, path);
  if (
    !isNotice(data) ||
    data.eventType !== notice.eventType ||
    !sameId(data.eventId, notice.eventId) ||
    !sameId(data.resourceId, notice.resourceId) ||
    !sameId(data.notificationId, notice.notificationId) ||
    data.resourceVersion !== notice.resourceVersion ||
    (notice.eventType === "plan.derived" &&
      (data.eventType !== "plan.derived" || !sameId(data.childId, notice.childId)))
  ) {
    throw new NotificationError(
      notice.eventType === "plan.derived"
        ? "此消息与原计划版本不一致。"
        : "此消息与原事项分派不一致。",
      404,
    );
  }
  requireScope(scope, data);
  return data;
}

export async function deadLetters(scope: Scope, cursor: string | null) {
  const result = await request(
    scope,
    "/notifications/dead-letters" + (cursor ? `?${new URLSearchParams({ cursor })}` : ""),
  );
  if (!Array.isArray(result.data) || !result.data.every(isDeadLetter)) {
    throw new NotificationError("投递失败记录格式无效。", 0);
  }
  return { items: result.data, cursor: result.cursor };
}

export async function replay(scope: Scope, dead: DeadLetter, key: string): Promise<void> {
  const { data } = await request(
    scope,
    `/notifications/dead-letters/${dead.eventId}/replay`,
    "POST",
    { expectedRevision: dead.revision },
    key,
  );
  if (
    !object(data) ||
    !isUuid(data.eventId) ||
    !sameId(data.eventId, dead.eventId) ||
    data.state !== "queued" ||
    !isTimestamp(data.queuedAt) ||
    !isPositiveInteger(data.revision)
  ) {
    throw new NotificationError("重发排队状态暂未核对。", 0);
  }
}
