import { publishOfflineInvalidation } from "../child-context/offline-access.ts";
import { isErrorResponse, isIdentityResponse } from "./contracts.ts";
import type { IdentityResponse, SessionMetadata } from "./contracts.ts";

export type AccountAction = "restore" | "login" | "logout";

export class AccountError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly requestId: string | null = null,
    readonly credentialError = false,
    readonly retryAt: number | null = null,
  ) {
    super(message);
    this.name = "AccountError";
  }
}

function retryTime(response: Response): number | null {
  const header = response.headers.get("Retry-After");
  if (!header) return null;
  const seconds = /^\d+$/.test(header) ? Number(header) : null;
  const timestamp = seconds === null ? Date.parse(header) : Date.now() + seconds * 1000;
  return Number.isFinite(timestamp) && timestamp > Date.now() ? timestamp : null;
}

function errorMessage(status: number, action: AccountAction): string {
  if (status === 401) {
    return action === "login"
      ? "凭证无效、已过期或已使用，请获取新凭证后重试。"
      : "当前会话已失效，请重新登录。";
  }
  if (status === 403) {
    return action === "logout"
      ? "退出请求未获允许，请重新读取账号后再试。"
      : "当前请求未获允许，请确认身份接入权限后重试。";
  }
  if (status === 422) return "提交内容不符合要求，请检查登录凭证后重试。";
  if (status === 429) return "请求较频繁，请稍候重试。";
  if (status === 404 || status >= 500) return "账号服务暂不可用，请稍后重试。";
  return "这次操作未完成，请重试。";
}

async function request(
  path: string,
  action: AccountAction,
  signal: AbortSignal,
  options: RequestInit = {},
): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(`/api/v1${path}`, {
      ...options,
      signal,
      credentials: "same-origin",
      cache: "no-store",
      redirect: "error",
      headers: { Accept: "application/json", ...options.headers },
    });
  } catch {
    throw new AccountError(
      signal.aborted
        ? "连接超时，请重新读取账号后再试。"
        : "暂时连接不到账号服务，请检查网络后重试。",
      0,
    );
  }
  if (!response.ok) {
    let payload: unknown = null;
    try {
      payload = await response.json();
    } catch {
      payload = null;
    }
    const details = isErrorResponse(payload) ? payload.error : null;
    const rawId = details?.requestId ?? response.headers.get("X-Request-ID");
    const requestId = rawId && /^[\w.:-]{1,120}$/.test(rawId) ? rawId : null;
    const credentialError =
      action === "login" &&
      (response.status === 401 ||
        details?.fieldErrors.some((field) => field.field === "credential") === true);
    throw new AccountError(
      errorMessage(response.status, action),
      response.status,
      requestId,
      credentialError,
      retryTime(response),
    );
  }
  return response;
}

async function readIdentity(response: Response): Promise<IdentityResponse> {
  let payload: unknown;
  try {
    payload = await response.json();
  } catch {
    throw new AccountError("暂时无法读取账号响应，请重新读取账号。", 0);
  }
  if (!isIdentityResponse(payload)) {
    throw new AccountError("账号响应不完整，请重新读取账号；仍失败时请联系服务维护人员。", 0);
  }
  return payload;
}

export async function restoreSession(signal: AbortSignal): Promise<IdentityResponse> {
  return readIdentity(await request("/me", "restore", signal));
}

export async function login(credential: string, signal: AbortSignal): Promise<IdentityResponse> {
  const identity = await readIdentity(
    await request("/session/login", "login", signal, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ credential }),
    }),
  );
  publishOfflineInvalidation();
  return identity;
}

export async function logout(meta: SessionMetadata, signal: AbortSignal): Promise<void> {
  const response = await request("/session/logout", "logout", signal, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-CSRF-Token": meta.csrfToken },
    body: JSON.stringify({ sessionId: meta.sessionId }),
  });
  if (response.status !== 204) {
    throw new AccountError("尚未收到明确的退出结果，请重新读取账号确认会话状态。", 0);
  }
  publishOfflineInvalidation();
}
