import type { ConsentPurpose } from "../consents/contracts.ts";

const offlineLifetime = 15 * 60 * 1000;
const changeEvent = "shenban.offline-access-changed";
type OptionalPurpose = Exclude<ConsentPurpose, "service">;

export interface AccessClock {
  readonly wall: number;
  readonly monotonic: number;
}

export function accessClock(): AccessClock {
  return { wall: Date.now(), monotonic: performance.now() };
}

export function offlineDeadline(
  requestStarted: AccessClock,
  serverTime: string,
  limits: readonly (string | null)[],
): AccessClock | null {
  const server = Date.parse(serverTime);
  const lifetime = Math.min(
    offlineLifetime,
    ...limits.map((limit) => (limit === null ? offlineLifetime : Date.parse(limit) - server)),
  );
  if (!Number.isFinite(server) || !Number.isFinite(lifetime) || lifetime <= 0) return null;
  const deadline = {
    wall: requestStarted.wall + lifetime,
    monotonic: requestStarted.monotonic + lifetime,
  };
  return remainingOfflineTime(deadline) > 0 ? deadline : null;
}

export function remainingOfflineTime(deadline: AccessClock): number {
  return Math.min(deadline.wall - Date.now(), deadline.monotonic - performance.now());
}

export function publishOfflineInvalidation(
  childId: string | null = null,
  purpose?: OptionalPurpose,
): void {
  if (typeof window === "undefined") return;
  const detail = childId !== null && purpose ? { childId, purpose } : childId;
  window.dispatchEvent(new CustomEvent(changeEvent, { detail }));
  try {
    const channel = new BroadcastChannel(changeEvent);
    channel.postMessage(detail);
    channel.close();
  } catch {}
}

export function watchOfflineInvalidation(
  clear: (childId: string | null) => void,
  purpose?: OptionalPurpose,
): void {
  if (typeof window === "undefined") return;
  const accept = (value: unknown) => {
    if (value === null || typeof value === "string") clear(value);
    else if (
      purpose &&
      value !== null &&
      typeof value === "object" &&
      "purpose" in value &&
      value.purpose === purpose &&
      "childId" in value &&
      typeof value.childId === "string"
    )
      clear(value.childId);
  };
  window.addEventListener(changeEvent, (event) => {
    if (event instanceof CustomEvent) accept(event.detail);
  });
  try {
    const channel = new BroadcastChannel(changeEvent);
    channel.addEventListener("message", (event: MessageEvent<unknown>) => {
      if (event.origin === location.origin) accept(event.data);
    });
    window.addEventListener("pagehide", (event) => {
      if (!event.persisted) channel.close();
    });
  } catch {}
}
