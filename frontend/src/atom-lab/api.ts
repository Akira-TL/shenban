import { isObject } from "../member-invitations/primitives.ts";

const base = "/api/v1/atom-lab";
const statuses = [
  "queued",
  "running",
  "stopping",
  "completed",
  "stopped",
  "failed",
  "cancelled",
  "unknown",
] as const;

export interface Job {
  readonly id: string;
  readonly action: "play" | "record";
  readonly status: (typeof statuses)[number];
  readonly audioAvailable: boolean;
  readonly sampleCount: number | null;
}

export type Action = Job["action"] | "stop";

export interface State {
  readonly online: boolean;
  readonly lastSeenAt: string | null;
  readonly job: Job | null;
}

export class LabError extends Error {
  constructor(readonly status: number) {
    super(`联测服务返回 ${status}`);
  }
}

function isJob(value: unknown): value is Job {
  return (
    isObject(value) &&
    typeof value.id === "string" &&
    value.id.length > 0 &&
    (value.action === "play" || value.action === "record") &&
    statuses.some((status) => status === value.status) &&
    typeof value.audioAvailable === "boolean" &&
    (value.sampleCount === null ||
      (typeof value.sampleCount === "number" &&
        Number.isSafeInteger(value.sampleCount) &&
        value.sampleCount >= 0))
  );
}

function isState(value: unknown): value is State {
  return (
    isObject(value) &&
    typeof value.online === "boolean" &&
    (value.lastSeenAt === null || typeof value.lastSeenAt === "string") &&
    (value.job === null || isJob(value.job))
  );
}

export async function requestState(
  signal: AbortSignal,
  write?: { readonly action: Action; readonly csrfToken: string },
): Promise<State> {
  const headers = new Headers({ Accept: "application/json" });
  if (write) {
    headers.set("Content-Type", "application/json");
    headers.set("X-CSRF-Token", write.csrfToken);
  }
  const response = await fetch(`${base}/${write ? "actions" : "state"}`, {
    method: write ? "POST" : "GET",
    body: write ? JSON.stringify({ action: write.action }) : undefined,
    signal,
    credentials: "same-origin",
    cache: "no-store",
    redirect: "error",
    headers,
  });
  if (!response.ok) throw new LabError(response.status);
  const payload: unknown = await response.json();
  if (!isState(payload)) throw new Error("无法核对设备状态响应。");
  return payload;
}

export function audioPath(job: Job): string {
  return `${base}/audio/${encodeURIComponent(job.id)}`;
}
