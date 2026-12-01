import type { ApiMeta, ApiResponse } from "../member-invitations/contracts.ts";
import { isMemberInvitationApiResponse } from "../member-invitations/guards.ts";
import { MemberInvitationError, memberInvitationRequest } from "../member-invitations/http.ts";
import { isUuid } from "../member-invitations/primitives.ts";
import type { MemberErrorOptions, MemberFailureKind } from "../members/contracts.ts";
import { memberErrorDetails } from "../members/guards.ts";
import { MemberError } from "../members/http.ts";
import type { PatchMember } from "./contracts.ts";
import { isMemberMutationMeta } from "./guards.ts";

interface ErrorOptions extends MemberErrorOptions {
  readonly outcomeUnknown?: boolean;
}

export class MemberMutationError extends MemberError {
  readonly outcomeUnknown: boolean;

  constructor(message: string, options: ErrorOptions = {}) {
    super(message, options);
    this.name = "MemberMutationError";
    this.outcomeUnknown = options.outcomeUnknown ?? false;
  }
}

const unknownOutcome =
  "提交结果尚未确认，请保留原提交标识和相同内容，重新登录或恢复权限后核对原操作。";

function failureMessage(status: number, code: string | null, kind: MemberFailureKind): string {
  if (kind === "aborted") return "成员请求已取消。";
  if (kind === "timeout") return "成员请求超时。";
  if (kind === "network") return "成员服务网络连接中断。";
  if (kind === "contract") return "成员响应未满足完整契约，请重新读取。";
  if (code === "IDEMPOTENCY_MISMATCH") return "原提交标识已用于不同内容，请核对原操作。";
  if (code === "REVISION_CONFLICT") return "成员版本已有变化，请保留草稿并重新读取。";
  if (status === 401) return "会话已失效，请重新登录。";
  if (status === 403) return "当前账号没有所选机构的相应成员权限。";
  if (status === 404) return "没有当前账号可读取的机构、成员或操作。";
  if (status === 409) return "成员资格、权限或操作状态已有变化，请重新核对。";
  if (status === 410) return "成员资格或本次操作已过期，请重新读取。";
  if (status === 400 || status === 422) return "成员请求内容无效，请核对标出的字段。";
  if (status === 429) return "成员请求过于频繁，请稍后重试。";
  return "成员服务暂不可用，请稍后重新读取。";
}

export function invalidResponse(reply: ApiResponse<unknown>, write = false): MemberMutationError {
  return new MemberMutationError(
    "返回的机构、成员、版本或原操作不一致，请重新读取。" + (write ? unknownOutcome : ""),
    { status: 200, kind: "contract", requestId: reply.meta.requestId, outcomeUnknown: write },
  );
}

export async function readRequest<T>(
  path: string,
  guard: (data: unknown) => data is T,
  headers: Headers,
  signal: AbortSignal | undefined,
  metaGuard: (meta: unknown) => meta is ApiMeta,
): Promise<ApiResponse<T>> {
  try {
    return await memberInvitationRequest(path, guard, headers, signal, undefined, { metaGuard });
  } catch (error) {
    if (!(error instanceof MemberInvitationError)) throw error;
    const details = error.details;
    throw new MemberMutationError(failureMessage(error.status, details?.code ?? null, error.kind), {
      status: error.status,
      kind: error.kind,
      requestId: error.requestId,
      retryAt: error.retryAt,
      code: details?.code,
      retryable: details?.retryable ?? (error.kind === "network" || error.kind === "timeout"),
      fieldErrors: details?.fieldErrors,
      currentRevision: details?.currentRevision,
      outcomeUnknown: error.outcomeUnknown,
    });
  }
}

function retryAt(response: Response): number | null {
  const value = response.headers.get("Retry-After");
  if (!value) return null;
  const now = Date.now();
  const time = /^\d+$/.test(value) ? now + Number(value) * 1000 : Date.parse(value);
  return Number.isSafeInteger(time) && time >= now ? time : null;
}

function interrupted(
  caller: AbortSignal | undefined,
  timeout: AbortSignal,
  response?: Response,
): MemberMutationError {
  const kind = caller?.aborted ? "aborted" : timeout.aborted ? "timeout" : "network";
  const headerId = response?.headers.get("X-Request-ID");
  return new MemberMutationError(
    failureMessage(response?.status ?? 0, null, kind) + unknownOutcome,
    {
      status: response?.status,
      kind,
      requestId: isUuid(headerId) ? headerId : null,
      retryable: kind !== "aborted",
      outcomeUnknown: true,
    },
  );
}

export async function patchRequest<T>(
  path: string,
  guard: (data: unknown) => data is T,
  headers: Headers,
  body: PatchMember,
  signal?: AbortSignal,
): Promise<ApiResponse<T>> {
  if (signal?.aborted)
    throw new MemberMutationError("成员提交已取消，请保留草稿。", { kind: "aborted" });
  const timeout = AbortSignal.timeout(15_000);
  const combined = signal ? AbortSignal.any([signal, timeout]) : timeout;
  headers.set("Accept", "application/json");
  let response: Response;
  try {
    response = await fetch(`/api/v1${path}`, {
      method: "PATCH",
      headers,
      body: JSON.stringify(body),
      mode: "same-origin",
      credentials: "same-origin",
      cache: "no-store",
      redirect: "error",
      signal: combined,
    });
  } catch {
    throw interrupted(signal, timeout);
  }
  const headerId = response.headers.get("X-Request-ID");
  const requestId = isUuid(headerId) ? headerId : null;
  const json =
    response.headers.get("Content-Type")?.split(";", 1)[0]?.trim().toLowerCase() ===
    "application/json";
  let value: unknown;
  try {
    value = await response.json();
  } catch {
    if (combined.aborted) throw interrupted(signal, timeout, response);
    throw new MemberMutationError("未收到完整的成员响应。" + unknownOutcome, {
      status: response.status,
      kind: "contract",
      requestId,
      retryAt: retryAt(response),
      outcomeUnknown: true,
    });
  }
  if (combined.aborted) throw interrupted(signal, timeout, response);
  if (!response.ok) {
    const parsed = json ? memberErrorDetails(value) : null;
    const details = parsed && (headerId === null || parsed.requestId === requestId) ? parsed : null;
    const outcomeUnknown = response.status >= 500 || response.status === 408 || details === null;
    throw new MemberMutationError(
      failureMessage(response.status, details?.code ?? null, "http") +
        (outcomeUnknown ? unknownOutcome : ""),
      {
        status: response.status,
        kind: "http",
        requestId: details?.requestId ?? requestId,
        code: details?.code,
        retryable: details?.retryable ?? false,
        fieldErrors: details?.fieldErrors,
        currentRevision: details?.currentRevision,
        retryAt: retryAt(response),
        outcomeUnknown,
      },
    );
  }
  if (
    response.status !== 200 ||
    !json ||
    response.redirected ||
    !isMemberInvitationApiResponse(value, guard, isMemberMutationMeta) ||
    (headerId !== null && value.meta.requestId !== requestId)
  )
    throw new MemberMutationError("成员响应未满足完整契约。" + unknownOutcome, {
      status: response.status,
      kind: "contract",
      requestId,
      outcomeUnknown: true,
    });
  return value;
}
