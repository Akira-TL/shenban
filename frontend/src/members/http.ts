import type {
  MemberErrorOptions,
  MemberFailureKind,
  MemberFieldError,
  MemberPageResponse,
} from "./contracts.ts";
import {
  isMemberPageResponse,
  memberErrorDetails,
  memberRequestId,
  memberResponseRequestId,
} from "./guards.ts";

export class MemberError extends Error {
  readonly status: number;
  readonly kind: MemberFailureKind;
  readonly requestId: string | null;
  readonly retryable: boolean;
  readonly fieldErrors: readonly MemberFieldError[];
  readonly code: string | null;
  readonly retryAt: number | null;
  readonly currentRevision: number | null;

  constructor(message: string, options: MemberErrorOptions = {}) {
    super(message);
    this.name = "MemberError";
    this.status = options.status ?? 0;
    this.kind = options.kind ?? "http";
    this.requestId = options.requestId ?? null;
    this.retryable = options.retryable ?? false;
    this.fieldErrors = options.fieldErrors ?? [];
    this.code = options.code ?? null;
    this.retryAt = options.retryAt ?? null;
    this.currentRevision = options.currentRevision ?? null;
  }
}

function httpMessage(status: number): string {
  if (status === 401) return "会话已失效，请重新登录后读取成员。";
  if (status === 403) return "当前账号没有该机构的成员读取权限，请重新核对账号与机构。";
  if (status === 404) return "成员服务或机构不可读取，请重新核对当前机构。";
  if (status === 409) return "成员状态或分页条件已变化，请从第一页重新读取。";
  if (status === 410) return "本次分页已过期，请从第一页重新读取。";
  if (status === 422) return "成员查询参数无效，请核对标出的字段。";
  if (status === 429) return "成员查询过于频繁，请稍后重试。";
  if (status >= 500) return "成员服务暂时不可用，请稍后重新读取。";
  return "暂时无法读取成员，请核对当前账号与查询条件。";
}

function retryTime(response: Response): number | null {
  const header = response.headers.get("Retry-After");
  if (!header) return null;
  const now = Date.now();
  const time = /^\d+$/.test(header) ? now + Number(header) * 1000 : Date.parse(header);
  return Number.isFinite(time) && time > now && time <= 8.64e15 ? time : null;
}

function httpError(response: Response, value: unknown): MemberError {
  const details = memberErrorDetails(value);
  const status = response.status;
  const retryable =
    status === 401 || status === 403 || status === 409 || status === 410 || status === 422
      ? false
      : (details?.retryable ?? (status === 429 || status >= 500));
  return new MemberError(httpMessage(status), {
    status,
    kind: "http",
    requestId: details?.requestId ?? memberRequestId(response.headers.get("X-Request-ID")),
    retryable,
    fieldErrors: details?.fieldErrors,
    code: details?.code,
    retryAt: retryTime(response),
    currentRevision: details?.currentRevision,
  });
}

function interrupted(
  caller: AbortSignal | undefined,
  timeout: AbortSignal,
  response?: Response,
): MemberError {
  const kind = caller?.aborted ? "aborted" : timeout.aborted ? "timeout" : "network";
  const message =
    kind === "aborted"
      ? "成员读取已取消。"
      : kind === "timeout"
        ? "成员读取超时，请重新读取。"
        : "暂时连接不到成员服务，请检查网络后重试。";
  return new MemberError(message, {
    kind,
    status: response?.status,
    requestId: memberRequestId(response?.headers.get("X-Request-ID")),
    retryable: kind !== "aborted",
  });
}

export async function memberRequest(
  orgId: string,
  query: URLSearchParams,
  signal?: AbortSignal,
): Promise<MemberPageResponse> {
  if (signal?.aborted) throw new MemberError("成员读取已取消。", { kind: "aborted" });
  const timeout = AbortSignal.timeout(15_000);
  const combined = signal ? AbortSignal.any([signal, timeout]) : timeout;
  let response: Response;
  try {
    response = await fetch(`/api/v1/ops/members?${query}`, {
      method: "GET",
      mode: "same-origin",
      cache: "no-store",
      credentials: "same-origin",
      redirect: "error",
      headers: { Accept: "application/json", "X-Organization-ID": orgId },
      signal: combined,
    });
  } catch {
    throw interrupted(signal, timeout);
  }
  let value: unknown;
  try {
    value = await response.json();
  } catch {
    if (combined.aborted) throw interrupted(signal, timeout, response);
    if (!response.ok) throw httpError(response, null);
    throw new MemberError("未收到完整的成员响应，请重新读取。", {
      status: response.status,
      kind: "contract",
      requestId: memberRequestId(response.headers.get("X-Request-ID")),
    });
  }
  if (combined.aborted) throw interrupted(signal, timeout, response);
  if (!response.ok) throw httpError(response, value);
  const requestId = memberRequestId(response.headers.get("X-Request-ID"));
  const contentType = response.headers.get("Content-Type")?.split(";")[0]?.trim().toLowerCase();
  if (
    response.status !== 200 ||
    response.redirected ||
    contentType !== "application/json" ||
    !isMemberPageResponse(value) ||
    (requestId !== null && value.meta.requestId !== requestId)
  ) {
    throw new MemberError("成员响应未满足分页契约，请重新读取。", {
      status: response.status,
      kind: "contract",
      requestId: requestId ?? memberResponseRequestId(value),
    });
  }
  return value;
}
