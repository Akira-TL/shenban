import { restoreSession } from "../../account/api.ts";
import type { IdentityResponse } from "../../account/contracts.ts";
import { isUuid, isTimestamp } from "../../member-invitations/primitives.ts";
import { object } from "./guards.ts";
import { ReadingError } from "./client.ts";

export async function session(signal: AbortSignal): Promise<IdentityResponse> {
  const s = await restoreSession(AbortSignal.any([signal, AbortSignal.timeout(15000)]));
  if (
    s.data.status !== "active" ||
    !isUuid(s.data.userId) ||
    !isUuid(s.meta.sessionId) ||
    !isTimestamp(s.meta.sessionExpiresAt) ||
    !isTimestamp(s.meta.serverTime) ||
    Date.parse(s.meta.sessionExpiresAt) <= Date.parse(s.meta.serverTime)
  )
    throw new ReadingError("阅读会话已失效。", 401);
  return s;
}
export async function activeChild(
  s: IdentityResponse,
  signal: AbortSignal,
): Promise<string | null> {
  if (!s.data.roles.includes("child")) return null;
  const res = await fetch("/api/v1/session/child", {
    signal: AbortSignal.any([signal, AbortSignal.timeout(15000)]),
    mode: "same-origin",
    credentials: "same-origin",
    redirect: "error",
    cache: "no-store",
  });
  if (!res.ok) throw new ReadingError("无法核对当前儿童会话，请由监护人重新进入。", res.status);
  const raw: unknown = await res.json();
  if (
    !object(raw) ||
    !object(raw.meta) ||
    raw.meta.sessionId !== s.meta.sessionId ||
    !object(raw.data) ||
    !isUuid(raw.data.childId) ||
    !Array.isArray(raw.data.capabilities) ||
    !raw.data.capabilities.includes("reading")
  )
    throw new ReadingError("当前会话没有可用的绘本阅读资格。", 403);
  return raw.data.childId;
}
