const offlineLifetime = 15 * 60 * 1000;
const changeEvent = "shenban.offline-access-changed";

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

export function publishOfflineInvalidation(): void {
  if (typeof window === "undefined") return;
  window.dispatchEvent(new Event(changeEvent));
  try {
    const channel = new BroadcastChannel(changeEvent);
    channel.postMessage(changeEvent);
    channel.close();
  } catch {}
}

export function watchOfflineInvalidation(clear: () => void): void {
  if (typeof window === "undefined") return;
  window.addEventListener(changeEvent, clear);
  try {
    const channel = new BroadcastChannel(changeEvent);
    channel.addEventListener("message", (event: MessageEvent<unknown>) => {
      if (event.origin === location.origin && event.data === changeEvent) clear();
    });
    window.addEventListener("pagehide", (event) => {
      if (!event.persisted) channel.close();
    });
  } catch {}
}
