import { isErrorResponse } from "../../account/contracts.ts";
import { readChildMode, WorkspaceError } from "../../child-workspace/session.ts";
import { isCursor, isTimestamp, isUuid, sameId } from "../../grants/api/primitives.ts";
import { object } from "../../plans/contracts.ts";

export class PracticeError extends Error {
  readonly status: number;
  readonly code?: string;

  constructor(message: string, status = 0, code?: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

export class PracticeConnectionError extends PracticeError {}

export interface ChildBinding {
  readonly childId: string;
  readonly sessionId: string;
}

export function accessDenied(error: unknown): boolean {
  return (
    (error instanceof WorkspaceError && [404, 410].includes(error.status)) ||
    ((error instanceof PracticeError || error instanceof WorkspaceError) &&
      (error.status === 401 || error.status === 403))
  );
}

export function practiceError(error: unknown): string {
  if (error instanceof PracticeError || error instanceof WorkspaceError) return error.message;
  return navigator.onLine ? "暂时无法连接练习服务，请重试。" : "当前网络离线，请联网后重试。";
}

async function connect<T>(response: Promise<T>, signal: AbortSignal): Promise<T> {
  try {
    return await response;
  } catch (error) {
    if (
      !signal.aborted &&
      (error instanceof TypeError ||
        (error instanceof DOMException && ["NetworkError", "TimeoutError"].includes(error.name)))
    )
      throw new PracticeConnectionError(practiceError(error));
    throw error;
  }
}

export async function boundChild(signal: AbortSignal, expected?: ChildBinding) {
  const { data, meta } = await connect(
    readChildMode(AbortSignal.any([signal, AbortSignal.timeout(15000)])),
    signal,
  );
  signal.throwIfAborted();
  if (!data) throw new PracticeError("请家长在孩子管理中开启儿童模式，再开始练习。", 403);
  if (
    expected &&
    (!sameId(data.childId, expected.childId) || !sameId(meta.sessionId, expected.sessionId))
  )
    throw new PracticeError("儿童模式已切换，请从训练中心重新进入。", 403);
  return { childId: data.childId, sessionId: meta.sessionId, dataOrigin: data.dataOrigin, meta };
}

interface Write<T> {
  readonly body: T;
  readonly csrf: string;
  readonly key: string;
}

export async function request<T, Input = never>(
  path: string,
  status: number,
  guard: (value: unknown) => value is T,
  pageSignal: AbortSignal,
  write?: Write<Input>,
) {
  const signal = AbortSignal.any([pageSignal, AbortSignal.timeout(15000)]);
  const headers = new Headers({ Accept: "application/json" });
  if (write) {
    headers.set("Content-Type", "application/json");
    headers.set("X-CSRF-Token", write.csrf);
    headers.set("Idempotency-Key", write.key);
  }
  const response = await connect(
    fetch(`/api/v1${path}`, {
      method: write ? "POST" : "GET",
      headers,
      body: write && JSON.stringify(write.body),
      credentials: "same-origin",
      mode: "same-origin",
      redirect: "error",
      cache: "no-store",
      signal,
    }),
    pageSignal,
  );
  const observedAt = performance.now();
  const raw: unknown = await response.json().catch(() => null);
  signal.throwIfAborted();
  if (response.status !== status) {
    const error = isErrorResponse(raw) ? raw.error : null;
    throw new PracticeError(
      error?.message ?? "练习服务暂时未返回所需结果。",
      response.status,
      error?.code,
    );
  }
  if (
    !object(raw) ||
    !object(raw.meta) ||
    !isUuid(raw.meta.requestId) ||
    response.headers.get("X-Request-ID") !== raw.meta.requestId ||
    !guard(raw.data)
  )
    throw new PracticeError("无法核对练习服务的返回资料，请重试。");
  const cursor = raw.meta.nextCursor ?? null;
  if (
    (cursor !== null && !isCursor(cursor)) ||
    (raw.meta.hasMore !== undefined && raw.meta.hasMore !== (cursor !== null))
  )
    throw new PracticeError("无法核对审核内容目录的翻页资料。");
  return {
    data: raw.data,
    serverTime: isTimestamp(raw.meta.serverTime) ? raw.meta.serverTime : null,
    observedAt,
    cursor,
  };
}
