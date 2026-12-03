import type { SessionMetadata } from "../account/contracts.ts";
import { publishOfflineInvalidation } from "../child-context/offline-access.ts";
import { isTimestamp, isUuid, noLaterThan, onlyKeys, sameId } from "../grants/api/primitives.ts";

export interface ChildMode {
  readonly childId: string;
  readonly nickname: string;
  readonly timezone: string;
  readonly capabilities: readonly string[];
  readonly dataOrigin: "real" | "synthetic";
}

export interface ChildModeReply {
  readonly data: ChildMode | null;
  readonly meta: SessionMetadata;
}

export class WorkspaceError extends Error {
  readonly status: number;

  constructor(message: string, status = 0) {
    super(message);
    this.name = "WorkspaceError";
    this.status = status;
  }
}

function childView(value: unknown): value is ChildMode {
  if (
    !value ||
    typeof value !== "object" ||
    !onlyKeys(value, ["childId", "nickname", "timezone", "capabilities", "dataOrigin"])
  )
    return false;
  return (
    "childId" in value &&
    isUuid(value.childId) &&
    "nickname" in value &&
    typeof value.nickname === "string" &&
    value.nickname.trim().length > 0 &&
    "timezone" in value &&
    typeof value.timezone === "string" &&
    value.timezone.trim().length > 0 &&
    "capabilities" in value &&
    Array.isArray(value.capabilities) &&
    value.capabilities.every((x: unknown) => typeof x === "string" && x.trim().length > 0) &&
    "dataOrigin" in value &&
    (value.dataOrigin === "synthetic" || value.dataOrigin === "real")
  );
}

function metadata(value: unknown): value is SessionMetadata {
  return (
    value !== null &&
    typeof value === "object" &&
    onlyKeys(value, ["requestId", "serverTime", "sessionId", "sessionExpiresAt", "csrfToken"]) &&
    "requestId" in value &&
    isUuid(value.requestId) &&
    "sessionId" in value &&
    isUuid(value.sessionId) &&
    "serverTime" in value &&
    isTimestamp(value.serverTime) &&
    "sessionExpiresAt" in value &&
    isTimestamp(value.sessionExpiresAt) &&
    !noLaterThan(value.sessionExpiresAt, value.serverTime) &&
    "csrfToken" in value &&
    typeof value.csrfToken === "string" &&
    /^[\x21-\x7e]{1,4096}$/.test(value.csrfToken)
  );
}

async function request(
  signal: AbortSignal,
  childId?: string,
  csrf?: string,
): Promise<ChildModeReply> {
  const headers = new Headers({ Accept: "application/json" });
  const write = childId !== undefined;
  if (write) {
    if (!isUuid(childId) || !csrf || !/^[\x21-\x7e]{1,4096}$/.test(csrf))
      throw new WorkspaceError("请重新核对孩子和监护人账号。");
    headers.set("Content-Type", "application/json");
    headers.set("X-CSRF-Token", csrf);
  }
  const response = await fetch("/api/v1/session/child", {
    method: write ? "POST" : "GET",
    headers,
    credentials: "same-origin",
    mode: "same-origin",
    redirect: "error",
    cache: "no-store",
    signal,
    ...(write ? { body: JSON.stringify({ childId, confirmed: true }) } : {}),
  });
  if (response.status !== 200) {
    const message =
      response.status === 401
        ? "请重新验证账号。"
        : [403, 404].includes(response.status)
          ? "当前身份或监护授权无法使用该儿童模式。"
          : "暂时无法核对儿童模式，请稍后再试。";
    throw new WorkspaceError(message, response.status);
  }
  const value: unknown = await response.json();
  if (
    !value ||
    typeof value !== "object" ||
    !onlyKeys(value, ["data", "meta"]) ||
    !("meta" in value) ||
    !metadata(value.meta) ||
    !("data" in value) ||
    !(value.data === null || childView(value.data)) ||
    response.headers.get("X-Request-ID") !== value.meta.requestId ||
    (childId && (!value.data || !sameId(value.data.childId, childId)))
  )
    throw new WorkspaceError("本次儿童会话资料无法核对，请重新读取当前模式。");
  return { data: value.data, meta: value.meta };
}

export function readChildMode(signal: AbortSignal): Promise<ChildModeReply> {
  return request(signal);
}

export async function activateChildMode(
  childId: string,
  csrf: string,
  signal: AbortSignal,
): Promise<ChildModeReply> {
  const mode = await request(signal, childId, csrf);
  publishOfflineInvalidation();
  return mode;
}
