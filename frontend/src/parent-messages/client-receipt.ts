import { isTimestamp, isUuid, sameId } from "../grants/api/primitives.ts";
import { object } from "../plans/contracts.ts";
import { DeliveryError } from "../training-delivery/api.ts";

export interface NotificationKey {
  readonly notificationId: string;
  readonly eventId: string;
}

export interface ClientReceipt extends NotificationKey {
  readonly deliveredAt: string;
  readonly receivedAt: string;
  readonly readAt: string | null;
}

function isReceipt(value: unknown): value is ClientReceipt {
  return (
    object(value) &&
    isUuid(value.notificationId) &&
    isUuid(value.eventId) &&
    isTimestamp(value.deliveredAt) &&
    isTimestamp(value.receivedAt) &&
    (value.readAt === null || isTimestamp(value.readAt))
  );
}

export async function sendClientReceipts(
  notices: readonly NotificationKey[],
  csrfToken: string,
  signal: AbortSignal,
  orgId?: string,
): Promise<readonly ClientReceipt[]> {
  const entries = notices.map(({ notificationId, eventId }) => ({ notificationId, eventId }));
  const headers = new Headers({
    Accept: "application/json",
    "Content-Type": "application/json",
    "X-CSRF-Token": csrfToken,
  });
  if (orgId) headers.set("X-Organization-ID", orgId);
  const path = orgId ? "/notifications/collaboration/acknowledge" : "/notifications/acknowledge";
  const response = await fetch("/api/v1" + path, {
    method: "POST",
    headers,
    body: JSON.stringify({ entries }),
    credentials: "same-origin",
    mode: "same-origin",
    redirect: "error",
    cache: "no-store",
    signal: AbortSignal.any([signal, AbortSignal.timeout(15000)]),
  });
  signal.throwIfAborted();
  if (!response.ok) throw new DeliveryError(response.status);
  const reply: unknown = await response.json();
  signal.throwIfAborted();
  if (
    !object(reply) ||
    !object(reply.meta) ||
    !isUuid(reply.meta.requestId) ||
    response.headers.get("X-Request-ID") !== reply.meta.requestId ||
    !Array.isArray(reply.data) ||
    reply.data.length !== entries.length ||
    !reply.data.every(isReceipt) ||
    reply.data.some((received, index) => {
      const expected = entries[index];
      return (
        !expected ||
        !sameId(received.eventId, expected.eventId) ||
        !sameId(received.notificationId, expected.notificationId)
      );
    })
  )
    throw new DeliveryError(0);
  return reply.data;
}
