import { isErrorResponse } from "../account/contracts.ts";
import { isChild, isContext, isOperation, isPrepared, isResponse } from "./contracts.ts";
import type {
  ApiResponse,
  Child,
  FieldError,
  OnboardingContext,
  OperationStatus,
  PreparedConsent,
  PrepareRequest,
} from "./contracts.ts";

export class OnboardingError extends Error {
  constructor(
    message: string,
    readonly status = 0,
    readonly fields: readonly FieldError[] = [],
    readonly requestId: string | null = null,
    readonly retryAt: number | null = null,
  ) {
    super(message);
    this.name = "OnboardingError";
  }
}

function retryAt(response: Response): number | null {
  const header = response.headers.get("Retry-After");
  if (!header) return null;
  const time = /^\d+$/.test(header) ? Date.now() + Number(header) * 1000 : Date.parse(header);
  return Number.isFinite(time) && time > Date.now() ? time : null;
}

function fallback(status: number): string {
  if (status === 401) return "会话已失效，请由监护人重新登录。";
  if (status === 403) return "当前操作未获允许，请核对账号及验证引用。";
  if (status === 404) return "暂时无法读取这项资料，请确认账号和操作状态。";
  if (status === 409) return "提交内容或状态存在冲突，草稿已保留，请先查询原操作。";
  if (status === 410) return "本次准备或验证已过期，请先查询状态。";
  if (status === 422) return "请检查标出的字段后再提交。";
  if (status === 429) return "请求较频繁，请稍候再试。";
  return "服务暂不可用，草稿已保留，请稍后重试。";
}

async function request<T>(
  path: string,
  guard: (data: unknown) => data is T,
  options: RequestInit = {},
  expectedStatus: readonly number[] = [200],
): Promise<ApiResponse<T>> {
  const signal = AbortSignal.timeout(15000);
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
    throw new OnboardingError(
      signal.aborted
        ? "连接超时，提交结果尚未确认。请查询操作状态。"
        : "网络连接中断，草稿已保留。请确认网络后查询操作状态。",
    );
  }
  let payload: unknown;
  try {
    payload = await response.json();
  } catch {
    throw new OnboardingError(
      "服务响应不完整，请重新查询操作状态。",
      response.ok ? 0 : response.status,
    );
  }
  if (!response.ok) {
    const error = isErrorResponse(payload) ? payload.error : null;
    throw new OnboardingError(
      error?.message ?? fallback(response.status),
      response.status,
      error?.fieldErrors ?? [],
      error?.requestId ?? null,
      retryAt(response),
    );
  }
  if (!expectedStatus.includes(response.status) || !isResponse(payload, guard)) {
    throw new OnboardingError("服务响应未满足完整契约，请查询操作状态后再继续。");
  }
  return payload;
}

export function readContext(): Promise<ApiResponse<OnboardingContext>> {
  return request("/onboarding/context", isContext);
}

export function prepareConsent(
  payload: PrepareRequest,
  csrfToken: string,
): Promise<ApiResponse<PreparedConsent>> {
  return request(
    "/onboarding/consents",
    isPrepared,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": csrfToken,
        "Idempotency-Key": payload.operationId,
      },
      body: JSON.stringify(payload),
    },
    [200, 201],
  );
}

export function createChild(
  payload: PrepareRequest,
  prepared: PreparedConsent,
  csrfToken: string,
  avatarAssetId?: string,
): Promise<ApiResponse<Child>> {
  return request(
    "/children",
    isChild,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": csrfToken,
        "Idempotency-Key": payload.operationId,
      },
      body: JSON.stringify({
        ...payload.profile,
        ...(avatarAssetId === undefined ? {} : { avatarAssetId }),
        verificationRef: payload.verificationRef,
        consentId: prepared.consentId,
      }),
    },
    [201],
  );
}

export function readOperation(operationId: string): Promise<ApiResponse<OperationStatus>> {
  return request(`/onboarding/operations/${encodeURIComponent(operationId)}`, isOperation);
}

export function readChild(childId: string): Promise<ApiResponse<Child>> {
  return request(`/children/${encodeURIComponent(childId)}`, isChild);
}

export interface UploadedAvatar {
  readonly assetId: string;
  readonly width: number;
  readonly height: number;
  readonly byteSize: number;
  readonly mimeType: "image/webp";
  readonly expiresAt: string | null;
  readonly dataOrigin: "synthetic" | "real";
}

function isUploadedAvatar(value: unknown): value is UploadedAvatar {
  return (
    typeof value === "object" &&
    value !== null &&
    "assetId" in value &&
    typeof value.assetId === "string" &&
    value.assetId.length > 0 &&
    "width" in value &&
    value.width === 512 &&
    "height" in value &&
    value.height === 512 &&
    "byteSize" in value &&
    typeof value.byteSize === "number" &&
    Number.isSafeInteger(value.byteSize) &&
    value.byteSize > 0 &&
    value.byteSize <= 800 * 1024 &&
    "mimeType" in value &&
    value.mimeType === "image/webp" &&
    "expiresAt" in value &&
    (value.expiresAt === null ||
      (typeof value.expiresAt === "string" && Number.isFinite(Date.parse(value.expiresAt)))) &&
    "dataOrigin" in value &&
    (value.dataOrigin === "synthetic" || value.dataOrigin === "real")
  );
}

export function uploadAvatar(
  file: File,
  prepared: PreparedConsent,
  operationId: string,
  csrfToken: string,
): Promise<ApiResponse<UploadedAvatar>> {
  const body = new FormData();
  body.append("file", file);
  return request(
    "/assets/avatar",
    isUploadedAvatar,
    {
      method: "POST",
      headers: {
        "X-CSRF-Token": csrfToken,
        "Idempotency-Key": `${operationId}:avatar`,
        "X-Onboarding-Consent": prepared.consentId,
      },
      body,
    },
    [201],
  );
}
