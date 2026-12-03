import { sameId } from "../grants/api/primitives.ts";
import { isChild, isResponse } from "../onboarding/contracts.ts";
import type { ApiResponse } from "../onboarding/contracts.ts";
import {
  errorDetails,
  isCompleted,
  isListReply,
  isManagementContext,
  isMutationReply,
  isTrainingLimit,
  isUploadedAvatar,
} from "./contracts.ts";
import type {
  ArchiveBody,
  Child,
  CompletedOperation,
  ErrorDetails,
  ListReply,
  ManagementContext,
  MutationReply,
  TrainingLimit,
  UpdateBody,
  UploadedAvatar,
} from "./contracts.ts";

export class ChildrenError extends Error {
  constructor(
    message: string,
    readonly status = 0,
    readonly details: ErrorDetails | null = null,
  ) {
    super(message);
    this.name = "ChildrenError";
  }
}

async function request<T>(
  path: string,
  guard: (value: unknown) => value is T,
  signal: AbortSignal,
  options: RequestInit = {},
  status = 200,
): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api/v1${path}`, {
      ...options,
      credentials: "same-origin",
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.any([signal, AbortSignal.timeout(15000)]),
      headers: { Accept: "application/json", ...options.headers },
    });
  } catch {
    throw new ChildrenError("连接中断或超时，请检查网络。已提交操作的结果需要继续查询。");
  }
  let value: unknown;
  try {
    value = await response.json();
  } catch {
    throw new ChildrenError(
      "未收到完整响应；请重新读取，提交结果请查询原操作。",
      response.ok ? 0 : response.status,
    );
  }
  if (!response.ok) {
    const details = errorDetails(value);
    const message =
      response.status === 401
        ? "会话已失效，请重新登录。"
        : response.status === 403
          ? "当前身份或关联不允许此操作，请重新核对权限。"
          : response.status === 429
            ? "请求较频繁，请稍后重试原操作。"
            : (details?.message ?? "服务暂时无法处理请求，请稍后重试。");
    throw new ChildrenError(message, response.status, details);
  }
  if (response.status !== status || !guard(value)) {
    throw new ChildrenError("服务响应不完整，请重新读取；提交结果请查询原操作。");
  }
  return value;
}

export function listChildren(
  query: string,
  cursor: string | null,
  signal: AbortSignal,
): Promise<ListReply> {
  const params = new URLSearchParams({ q: query, limit: "20" });
  if (cursor) params.set("cursor", cursor);
  return request(`/children?${params}`, isListReply, signal);
}

export async function readChild(childId: string, signal: AbortSignal): Promise<ApiResponse<Child>> {
  const reply = await request(
    `/children/${encodeURIComponent(childId)}`,
    (value): value is ApiResponse<Child> => isResponse(value, isChild),
    signal,
  );
  if (reply.data.childId !== childId || reply.data.status !== "active") {
    throw new ChildrenError("档案响应与所选儿童不一致，请重新核对儿童。", 404);
  }
  return reply;
}

async function requestTrainingLimit(
  childId: string,
  signal: AbortSignal,
  options?: RequestInit,
): Promise<TrainingLimit> {
  const reply = await request(
    `/children/${encodeURIComponent(childId)}/training-limit`,
    (value): value is ApiResponse<TrainingLimit> => isResponse(value, isTrainingLimit),
    signal,
    options,
  );
  if (!sameId(reply.data.childId, childId)) {
    throw new ChildrenError("训练时限的回执与当前儿童不一致。");
  }
  return reply.data;
}

export function readTrainingLimit(childId: string, signal: AbortSignal): Promise<TrainingLimit> {
  return requestTrainingLimit(childId, signal);
}

export async function writeTrainingLimit(
  childId: string,
  maxMinutes: number | null,
  expectedRevision: number,
  csrfToken: string,
  signal: AbortSignal,
): Promise<TrainingLimit> {
  const result = await requestTrainingLimit(childId, signal, {
    method: "PUT",
    headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken },
    body: JSON.stringify({ maxMinutes, expectedRevision }),
  });
  if (
    result.maxMinutes !== maxMinutes ||
    result.revision < expectedRevision ||
    result.revision > expectedRevision + 1
  ) {
    throw new ChildrenError("训练时限的保存回执无法核对。");
  }
  return result;
}

export function readContext(signal: AbortSignal): Promise<ApiResponse<ManagementContext>> {
  return request(
    "/onboarding/context",
    (value): value is ApiResponse<ManagementContext> => isResponse(value, isManagementContext),
    signal,
  );
}

export function readOperation(
  operationId: string,
  signal: AbortSignal,
): Promise<ApiResponse<CompletedOperation>> {
  return request(
    `/child-operations/${encodeURIComponent(operationId)}`,
    (value): value is ApiResponse<CompletedOperation> => isResponse(value, isCompleted),
    signal,
  );
}

export async function writeChild(
  childId: string,
  action: "update" | "archive",
  body: UpdateBody | ArchiveBody,
  operationId: string,
  csrfToken: string,
  signal: AbortSignal,
): Promise<MutationReply> {
  const result = await request(
    `/children/${encodeURIComponent(childId)}${action === "archive" ? "/archive" : ""}`,
    isMutationReply,
    signal,
    {
      method: action === "archive" ? "POST" : "PATCH",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": csrfToken,
        "Idempotency-Key": operationId,
      },
      body: JSON.stringify(body),
    },
  );
  if (
    result.meta.operationId !== operationId ||
    result.data.childId !== childId ||
    result.data.status !== (action === "archive" ? "archived" : "active")
  )
    throw new ChildrenError("提交响应与原操作不一致，请查询原操作确认结果。");
  return result;
}

export function uploadAvatar(
  file: File,
  childId: string,
  operationId: string,
  csrfToken: string,
  signal: AbortSignal,
): Promise<ApiResponse<UploadedAvatar>> {
  const body = new FormData();
  body.append("file", file);
  body.append("childId", childId);
  return request(
    "/assets/avatar",
    (value): value is ApiResponse<UploadedAvatar> => isResponse(value, isUploadedAvatar),
    signal,
    {
      method: "POST",
      headers: { "X-CSRF-Token": csrfToken, "Idempotency-Key": operationId },
      body,
    },
    201,
  );
}
