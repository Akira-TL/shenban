import type { ApiResponse, ConsentErrorDetails } from "./contracts.ts";
import { consentErrorDetails, isConsentResponse } from "./guards.ts";

export type ConsentFailureKind = "http" | "network" | "timeout" | "aborted" | "contract" | "input";

interface ConsentErrorOptions {
  readonly status?: number;
  readonly details?: ConsentErrorDetails | null;
  readonly retryAt?: number | null;
  readonly requestId?: string | null;
  readonly kind?: ConsentFailureKind;
  readonly outcomeUnknown?: boolean;
}

export class ConsentError extends Error {
  readonly status: number;
  readonly details: ConsentErrorDetails | null;
  readonly retryAt: number | null;
  readonly requestId: string | null;
  readonly kind: ConsentFailureKind;
  readonly outcomeUnknown: boolean;

  constructor(message: string, options: ConsentErrorOptions = {}) {
    super(message);
    this.name = "ConsentError";
    this.status = options.status ?? 0;
    this.details = options.details ?? null;
    this.retryAt = options.retryAt ?? null;
    this.requestId = options.requestId ?? this.details?.requestId ?? null;
    this.kind = options.kind ?? "http";
    this.outcomeUnknown = options.outcomeUnknown ?? false;
  }
}

function fallback(status: number): string {
  if (status === 401) return "会话已失效，请由监护人重新登录。";
  if (status === 403) return "当前账号没有这项用途同意的管理权限，请核对账号。";
  if (status === 404) return "没有可读取的用途同意或历史文档，请重新核对。";
  if (status === 409) return "同意或提交内容已有变化，请先查询原操作并重新读取当前状态。";
  if (status === 410) return "本次验证或操作已过期，请重新读取当前状态。";
  if (status === 422) return "提交内容不完整，请核对标出的字段。";
  if (status === 429) return "请求较频繁，请稍后重试。";
  return "用途同意服务暂不可用，请稍后重新读取。";
}

function retryAt(response: Response): number | null {
  const header = response.headers.get("Retry-After");
  if (!header) return null;
  const time = /^\d+$/.test(header) ? Date.now() + Number(header) * 1000 : Date.parse(header);
  return Number.isFinite(time) && time > Date.now() ? time : null;
}

function interrupted(signal: AbortSignal, timeout: AbortSignal, write: boolean): ConsentError {
  const kind = signal.aborted ? "aborted" : timeout.aborted ? "timeout" : "network";
  const message =
    kind === "aborted"
      ? "读取或提交已中断。"
      : kind === "timeout"
        ? "连接超时。"
        : "网络连接中断。";
  return new ConsentError(
    message + (write ? "提交结果尚未确认，请查询原操作或使用原幂等键重试。" : "请重新读取。"),
    { kind, outcomeUnknown: write },
  );
}

export function invalidConsentResponse(
  reply: ApiResponse<unknown>,
  outcomeUnknown = false,
): ConsentError {
  return new ConsentError("响应与原儿童、用途或操作不一致，请重新读取；提交结果请查询原操作。", {
    kind: "contract",
    requestId: reply.meta.requestId,
    outcomeUnknown,
  });
}

export async function consentRequest<T>(
  path: string,
  guard: (data: unknown) => data is T,
  signal?: AbortSignal,
  options: RequestInit = {},
  expectedStatus = 200,
): Promise<ApiResponse<T>> {
  const caller = signal ?? new AbortController().signal;
  if (caller.aborted) throw new ConsentError("读取或提交已取消。", { kind: "aborted" });
  const timeout = AbortSignal.timeout(15_000);
  const combined = AbortSignal.any([caller, timeout]);
  const write = options.method === "POST";
  const headers = new Headers(options.headers);
  headers.set("Accept", "application/json");
  let response: Response;
  try {
    response = await fetch(`/api/v1${path}`, {
      ...options,
      mode: "same-origin",
      credentials: "same-origin",
      cache: "no-store",
      redirect: "error",
      headers,
      signal: combined,
    });
  } catch {
    throw interrupted(caller, timeout, write);
  }
  const requestId = response.headers.get("X-Request-ID");
  let value: unknown;
  try {
    value = await response.json();
  } catch {
    if (combined.aborted) throw interrupted(caller, timeout, write);
    throw new ConsentError(
      response.ok
        ? "未收到完整响应，请重新读取；提交结果请查询原操作。"
        : fallback(response.status),
      {
        status: response.status,
        kind: response.ok ? "contract" : "http",
        requestId,
        retryAt: retryAt(response),
        outcomeUnknown: write && (response.ok || response.status >= 500),
      },
    );
  }
  if (combined.aborted) throw interrupted(caller, timeout, write);
  if (!response.ok) {
    const details = consentErrorDetails(value);
    throw new ConsentError(details?.message ?? fallback(response.status), {
      status: response.status,
      details,
      requestId: details?.requestId ?? requestId,
      retryAt: retryAt(response),
      outcomeUnknown: write && response.status >= 500,
    });
  }
  if (
    response.status !== expectedStatus ||
    !response.headers.get("Content-Type")?.toLowerCase().includes("application/json") ||
    !isConsentResponse(value, guard)
  ) {
    throw new ConsentError("服务响应未满足完整契约，请重新读取；提交结果请查询原操作。", {
      status: response.status,
      kind: "contract",
      requestId,
      outcomeUnknown: write,
    });
  }
  return value;
}
