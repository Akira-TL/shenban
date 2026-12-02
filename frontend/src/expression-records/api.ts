import { isErrorResponse } from "../account/contracts.ts";
import type { GrantReadMeta, GrantWriteMeta } from "../grants/api/contracts.ts";
import { writeHeaders } from "../grants/api/input.ts";
import {
  isGrantPageMeta,
  isGrantReadMeta,
  isGrantReply,
  isGrantWriteMeta,
} from "../grants/api/metadata.ts";
import { sameId } from "../grants/api/primitives.ts";
import {
  isList,
  isObject,
  isPositiveInteger,
  isTimestamp,
  isUuid,
  nullable,
  sameInstant,
} from "../member-invitations/primitives.ts";

export const categories = { daily: "日常表达", training: "训练表达", custom: "自定义" } as const;
export type Category = keyof typeof categories;

export interface ExpressionRecord {
  readonly recordId: string;
  readonly childId: string;
  readonly sessionId: string;
  readonly rawText: string | null;
  readonly confirmedText: string;
  readonly category: Category;
  readonly durationMs: number | null;
  readonly recordingId: string | null;
  readonly audioUrl: string | null;
  readonly occurredAt: string;
  readonly revision: number;
}

export interface Filters {
  readonly category: Category | null;
  readonly q: string;
  readonly start: string;
  readonly end: string;
}

interface RevisionBody {
  readonly expectedRevision: number;
  readonly confirmedText?: string;
  readonly category?: Category;
}

export interface RevisionOperation {
  readonly key: string;
  readonly body: RevisionBody;
}

export class RecordsError extends Error {
  constructor(
    message: string,
    readonly status = 0,
    readonly uncertain = false,
    readonly fields: readonly string[] = [],
  ) {
    super(message);
  }
}

export function isCategory(value: unknown): value is Category {
  return typeof value === "string" && Object.hasOwn(categories, value);
}

export function isAccessError(status: number): boolean {
  return status === 401 || status === 403 || status === 404;
}

function isRecord(value: unknown): value is ExpressionRecord {
  if (!isObject(value)) return false;
  const record: Partial<Readonly<Record<keyof ExpressionRecord, unknown>>> = value;
  return (
    isUuid(record.recordId) &&
    isUuid(record.childId) &&
    isUuid(record.sessionId) &&
    (record.rawText === null || typeof record.rawText === "string") &&
    typeof record.confirmedText === "string" &&
    isCategory(record.category) &&
    (record.durationMs === null ||
      (typeof record.durationMs === "number" &&
        Number.isSafeInteger(record.durationMs) &&
        record.durationMs >= 0)) &&
    nullable(record.recordingId, isUuid) &&
    (record.audioUrl === null || typeof record.audioUrl === "string") &&
    isTimestamp(record.occurredAt) &&
    isPositiveInteger(record.revision)
  );
}

function invalid(write = false): never {
  throw new RecordsError("返回的表达记录或版本无法核对。", 0, write);
}

export async function browserRequest(
  path: string,
  signal: AbortSignal,
  headers: Headers,
  body?: RevisionBody,
): Promise<Response> {
  const writing = body !== undefined;
  let response: Response;
  try {
    response = await fetch(path, {
      method: writing ? "PATCH" : "GET",
      body: writing ? JSON.stringify(body) : undefined,
      headers,
      signal,
      credentials: "same-origin",
      mode: "same-origin",
      cache: "no-store",
      redirect: "error",
    });
    signal.throwIfAborted();
  } catch {
    throw new RecordsError("连接中断或超时，请重试。", 0, writing);
  }
  if (isAccessError(response.status)) {
    void response.body?.cancel().catch(() => {});
    throw new RecordsError("当前会话无法访问所选内容。", response.status);
  }
  return response;
}

async function readReply(
  path: string,
  signal: AbortSignal,
  operation?: RevisionOperation,
  csrf = "",
) {
  const combined = AbortSignal.any([signal, AbortSignal.timeout(15_000)]);
  const headers = operation
    ? writeHeaders(operation.key, csrf)
    : new Headers({ Accept: "application/json" });
  const response = await browserRequest(path, combined, headers, operation?.body);
  const json =
    response.headers.get("Content-Type")?.split(";")[0]?.trim().toLowerCase() ===
    "application/json";
  const value: unknown = json ? await response.json().catch(() => null) : null;
  if (combined.aborted && response.status !== 409) invalid(!!operation);
  if (!response.ok) {
    const error = isErrorResponse(value) ? value.error : null;
    const fields = error?.fieldErrors.map((field) => field.field) ?? [];
    const messages: Partial<Record<number, string>> = {
      409: "记录或原提交状态已有变化。",
      422: operation ? "提交的内容未通过校验，请核对输入。" : "请核对搜索文字和日期范围。",
      429: "请求较频繁，请稍后再试。",
    };
    const uncertain = !!operation && (response.status >= 500 || response.status === 408 || !error);
    throw new RecordsError(
      messages[response.status] ?? "表达记录服务暂不可用，请重试。",
      response.status,
      uncertain,
      fields,
    );
  }
  if (response.status !== 200 || response.redirected) invalid(!!operation);
  return { value, requestId: response.headers.get("X-Request-ID") };
}

export async function listRecords(
  childId: string,
  filters: Filters,
  cursor: string | null,
  signal: AbortSignal,
) {
  const params = new URLSearchParams({ limit: "20" });
  if (filters.category) params.set("category", filters.category);
  if (filters.q) params.set("q", filters.q);
  if (filters.start) params.set("start", filters.start);
  if (filters.end) params.set("end", filters.end);
  if (cursor) params.set("cursor", cursor);
  const { value, requestId } = await readReply(
    `/api/v1/children/${encodeURIComponent(childId)}/expression-records?${params}`,
    signal,
  );
  const records = (data: unknown): data is readonly ExpressionRecord[] => isList(data, isRecord);
  if (!isGrantReply(value, records, isGrantPageMeta)) invalid();
  const { data, meta } = value;
  if (
    (requestId !== null && requestId !== meta.requestId) ||
    (meta.hasMore && (!data.length || meta.nextCursor === cursor)) ||
    new Set(data.map((record) => record.recordId.toLowerCase())).size !== data.length ||
    data.some(
      (record) =>
        !sameId(record.childId, childId) ||
        record.recordingId !== null ||
        record.audioUrl !== null ||
        (filters.category !== null && record.category !== filters.category),
    )
  )
    invalid();
  return { records: data, nextCursor: meta.nextCursor };
}

async function recordReply(
  expected: ExpressionRecord,
  signal: AbortSignal,
  operation?: RevisionOperation,
  csrf?: string,
): Promise<ExpressionRecord> {
  const { value, requestId } = await readReply(
    `/api/v1/expression-records/${encodeURIComponent(expected.recordId)}`,
    signal,
    operation,
    csrf,
  );
  const guard = operation ? isGrantWriteMeta : isGrantReadMeta;
  if (!isGrantReply<ExpressionRecord, GrantReadMeta | GrantWriteMeta>(value, isRecord, guard)) {
    invalid(!!operation);
  }
  const { data, meta } = value;
  if (
    (requestId !== null && requestId !== meta.requestId) ||
    meta.revision !== data.revision ||
    !sameId(data.recordId, expected.recordId) ||
    !sameId(data.childId, expected.childId) ||
    !sameId(data.sessionId, expected.sessionId) ||
    data.rawText !== expected.rawText ||
    !sameInstant(data.occurredAt, expected.occurredAt) ||
    data.revision < expected.revision
  )
    invalid(!!operation);
  if (operation) {
    const { key, body } = operation;
    if (
      meta.operationId !== key ||
      data.revision !== body.expectedRevision + 1 ||
      data.confirmedText !== (body.confirmedText ?? expected.confirmedText) ||
      data.category !== (body.category ?? expected.category)
    )
      invalid(true);
  }
  return data;
}

export function readRecord(expected: ExpressionRecord, signal: AbortSignal) {
  return recordReply(expected, signal);
}

export function reviseRecord(
  base: ExpressionRecord,
  operation: RevisionOperation,
  csrf: string,
  signal: AbortSignal,
) {
  return recordReply(base, signal, operation, csrf);
}
