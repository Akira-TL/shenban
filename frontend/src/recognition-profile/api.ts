import {
  isEmptyGrantMeta,
  isGrantReadMeta,
  isGrantReply,
  isGrantWriteMeta,
} from "../grants/api/metadata.ts";
import { sameId, uniqueIds } from "../grants/api/primitives.ts";
import {
  isList,
  isObject,
  isPositiveInteger,
  isTimestamp,
  isUuid,
} from "../member-invitations/primitives.ts";

export interface RecognitionProfile {
  readonly profileId: string;
  readonly childId: string;
  readonly version: number;
  readonly modelVersionId: string;
  readonly status: "ready" | "disabled" | "revoked";
  readonly active: boolean;
  readonly revision: number;
  readonly sourceSampleIds: readonly string[];
  readonly consentId: string;
  readonly verifiedAt: string;
  readonly activeVersion: number | null;
  readonly canEnable: boolean;
  readonly unavailableReason: string | null;
}

export interface ToggleOperation {
  readonly key: string;
  readonly active: boolean;
  readonly expectedRevision: number;
}

export class ProfileError extends Error {
  readonly status: number;

  constructor(message: string, status = 0) {
    super(message);
    this.status = status;
  }
}

function isProfile(value: unknown): value is RecognitionProfile {
  if (!isObject(value)) return false;
  const profile: Partial<Record<keyof RecognitionProfile, unknown>> = value;
  return (
    isUuid(profile.profileId) &&
    isUuid(profile.childId) &&
    isPositiveInteger(profile.version) &&
    typeof profile.modelVersionId === "string" &&
    profile.modelVersionId.trim().length > 0 &&
    (profile.status === "ready" || profile.status === "disabled" || profile.status === "revoked") &&
    isPositiveInteger(profile.revision) &&
    isList(profile.sourceSampleIds, isUuid) &&
    uniqueIds(profile.sourceSampleIds) &&
    isUuid(profile.consentId) &&
    isTimestamp(profile.verifiedAt) &&
    (profile.activeVersion === null ||
      (isPositiveInteger(profile.activeVersion) && profile.activeVersion <= profile.version)) &&
    profile.active === (profile.activeVersion === profile.version) &&
    typeof profile.canEnable === "boolean" &&
    (profile.unavailableReason === null || typeof profile.unavailableReason === "string")
  );
}

function isOptionalProfile(value: unknown): value is RecognitionProfile | null {
  return value === null || isProfile(value);
}

const messages: Partial<Record<number, string>> = {
  401: "会话已失效，请重新登录。",
  403: "当前账号没有管理此儿童识别档案的权限。",
  404: "无法读取所选儿童的识别档案。",
  409: "档案或适配条件已变化，请核对最新状态后重新确认。",
  422: "档案操作未通过校验，请核对最新状态。",
  429: "请求较频繁，请稍后重试。",
};

function invalid(): ProfileError {
  return new ProfileError("档案响应无法核对，请重新读取。");
}

async function exchange(childId: string, signal: AbortSignal, request?: RequestInit) {
  const headers = new Headers(request?.headers);
  headers.set("Accept", "application/json");
  const combined = AbortSignal.any([signal, AbortSignal.timeout(15_000)]);
  let response: Response;
  try {
    response = await fetch(`/api/v1/children/${encodeURIComponent(childId)}/recognition-profile`, {
      ...request,
      headers,
      signal: combined,
      credentials: "same-origin",
      mode: "same-origin",
      cache: "no-store",
      redirect: "error",
    });
  } catch {
    throw new ProfileError("档案服务连接中断或超时，请检查网络。");
  }
  if (!response.ok)
    throw new ProfileError(messages[response.status] ?? "档案服务暂不可用。", response.status);
  const type = response.headers.get("Content-Type")?.split(";", 1)[0]?.trim().toLowerCase();
  if (response.status !== 200 || response.redirected || type !== "application/json")
    throw invalid();
  const value: unknown = await response.json().catch(() => null);
  combined.throwIfAborted();
  return { value, requestId: response.headers.get("X-Request-ID") };
}

export async function readProfile(childId: string, signal: AbortSignal) {
  const { value, requestId } = await exchange(childId, signal);
  if (
    !isGrantReply(value, isOptionalProfile, isGrantReadMeta) &&
    !isGrantReply(value, isOptionalProfile, isEmptyGrantMeta)
  )
    throw invalid();
  const { data, meta } = value;
  if (
    (requestId !== null && requestId !== meta.requestId) ||
    meta.revision !== (data?.revision ?? null) ||
    (data !== null && !sameId(data.childId, childId))
  )
    throw invalid();
  return data;
}

export async function writeProfile(
  childId: string,
  operation: ToggleOperation,
  csrfToken: string,
  signal: AbortSignal,
) {
  const { key, active, expectedRevision } = operation;
  const { value, requestId } = await exchange(childId, signal, {
    method: "PATCH",
    headers: {
      "Content-Type": "application/json",
      "X-CSRF-Token": csrfToken,
      "Idempotency-Key": key,
    },
    body: JSON.stringify({ active, expectedRevision }),
  });
  if (!isGrantReply(value, isProfile, isGrantWriteMeta)) throw invalid();
  const { data, meta } = value;
  if (
    (requestId !== null && requestId !== meta.requestId) ||
    !sameId(meta.operationId, key) ||
    !sameId(data.childId, childId) ||
    meta.revision !== data.revision ||
    data.revision < expectedRevision
  )
    throw invalid();
  return data;
}
