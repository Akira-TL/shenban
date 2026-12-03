import type {
  ApiMeta,
  ApiResponse,
  MemberInvitationErrorDetails,
  MemberInvitationFailureKind,
  MemberInvitationRequestBody,
} from "./contracts.ts";
import {
  isMemberInvitationApiResponse,
  isUuid,
  memberInvitationErrorDetails,
  memberInvitationFailureMessage,
} from "./guards.ts";

interface MemberInvitationErrorOptions {
  readonly status?: number;
  readonly details?: MemberInvitationErrorDetails | null;
  readonly retryAt?: number | null;
  readonly requestId?: string | null;
  readonly kind?: MemberInvitationFailureKind;
  readonly outcomeUnknown?: boolean;
}

export class MemberInvitationError extends Error {
  readonly status: number;
  readonly details: MemberInvitationErrorDetails | null;
  readonly retryAt: number | null;
  readonly requestId: string | null;
  readonly kind: MemberInvitationFailureKind;
  readonly outcomeUnknown: boolean;

  constructor(message: string, options: MemberInvitationErrorOptions = {}) {
    super(message);
    this.name = "MemberInvitationError";
    this.status = options.status ?? 0;
    this.details = options.details ?? null;
    this.retryAt = options.retryAt ?? null;
    this.requestId = options.requestId ?? this.details?.requestId ?? null;
    this.kind = options.kind ?? "http";
    this.outcomeUnknown = options.outcomeUnknown ?? false;
  }
}

const unknownOutcome =
  "提交结果尚未确认，请保留原提交标识和相同内容重试，或在有权范围重新读取当前状态。";

interface MemberInvitationRequestOptions {
  readonly method?: "GET" | "POST";
  readonly expectedStatus?: 200 | 201 | 202;
  readonly metaGuard?: (meta: unknown) => meta is ApiMeta;
  readonly additionalErrorCodes?: readonly string[];
}

function interrupted(
  caller: AbortSignal,
  timeout: AbortSignal,
  write: boolean,
): MemberInvitationError {
  const kind = caller.aborted ? "aborted" : timeout.aborted ? "timeout" : "network";
  const message =
    kind === "aborted"
      ? "请求已中断。"
      : kind === "timeout"
        ? "邀请请求超时。"
        : "邀请服务网络连接中断。";
  return new MemberInvitationError(message + (write ? unknownOutcome : "请重新读取。"), {
    kind,
    outcomeUnknown: write,
  });
}

function retryAt(response: Response): number | null {
  const value = response.headers.get("Retry-After");
  if (!value) return null;
  const time = /^\d+$/.test(value) ? Date.now() + Number(value) * 1000 : Date.parse(value);
  return Number.isSafeInteger(time) && time >= Date.now() ? time : null;
}

export function invalidMemberInvitationResponse(
  reply: ApiResponse<unknown>,
  outcomeUnknown = false,
): MemberInvitationError {
  return new MemberInvitationError(
    "返回的机构、邀请内容、版本或原操作不一致，请重新读取。" +
      (outcomeUnknown ? unknownOutcome : ""),
    { kind: "contract", requestId: reply.meta.requestId, outcomeUnknown },
  );
}

export async function memberInvitationRequest<T, Body extends object = MemberInvitationRequestBody>(
  path: string,
  guard: (data: unknown) => data is T,
  headers: Headers,
  signal?: AbortSignal,
  body?: Body,
  options: MemberInvitationRequestOptions = {},
): Promise<ApiResponse<T>> {
  const write = body !== undefined;
  const caller = signal ?? new AbortController().signal;
  const timeout = AbortSignal.timeout(15_000);
  if (caller.aborted) throw interrupted(caller, timeout, write);
  const combined = AbortSignal.any([caller, timeout]);
  headers.set("Accept", "application/json");
  let response: Response;
  try {
    response = await fetch(`/api/v1${path}`, {
      method: options.method ?? (write ? "POST" : "GET"),
      headers,
      ...(write ? { body: JSON.stringify(body) } : {}),
      mode: "same-origin",
      credentials: "same-origin",
      cache: "no-store",
      redirect: "error",
      signal: combined,
    });
  } catch {
    throw interrupted(caller, timeout, write);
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
    if (combined.aborted) throw interrupted(caller, timeout, write);
    throw new MemberInvitationError(
      "未收到完整的邀请响应。" + (write ? unknownOutcome : "请重新读取。"),
      {
        status: response.status,
        kind: "contract",
        requestId,
        retryAt: retryAt(response),
        outcomeUnknown: write,
      },
    );
  }
  if (combined.aborted) throw interrupted(caller, timeout, write);
  if (!response.ok) {
    const parsed = json
      ? memberInvitationErrorDetails(value, response.status, options.additionalErrorCodes)
      : null;
    const details = parsed && (headerId === null || parsed.requestId === requestId) ? parsed : null;
    const outcomeUnknown =
      write && (response.status >= 500 || response.status === 408 || details === null);
    throw new MemberInvitationError(
      (details?.message ?? memberInvitationFailureMessage(response.status)) +
        (outcomeUnknown ? unknownOutcome : ""),
      {
        status: response.status,
        details,
        requestId,
        retryAt: retryAt(response),
        outcomeUnknown,
      },
    );
  }
  if (
    response.status !== (options.expectedStatus ?? (write ? 201 : 200)) ||
    !json ||
    response.redirected ||
    !isMemberInvitationApiResponse(value, guard, options.metaGuard) ||
    (headerId !== null && value.meta.requestId !== requestId)
  )
    throw new MemberInvitationError(
      "邀请响应未满足完整契约。" + (write ? unknownOutcome : "请重新读取。"),
      { status: response.status, kind: "contract", requestId, outcomeUnknown: write },
    );
  return value;
}
