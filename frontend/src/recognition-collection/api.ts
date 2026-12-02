import type { SessionMetadata } from "../account/contracts.ts";
import { readChildMode, WorkspaceError } from "../child-workspace/session.ts";
import { GrantError } from "../grants/api/errors.ts";
import {
  isEmptyGrantMeta,
  isGrantPageMeta,
  isGrantReply,
  isGrantWriteMeta,
} from "../grants/api/metadata.ts";
import { sameId } from "../grants/api/primitives.ts";
import type { ApiMeta } from "../member-invitations/contracts.ts";
import { isList } from "../member-invitations/primitives.ts";
import { isCollection, isDirectory } from "./contracts.ts";
import type { CollectionDirectory, CollectionMutation, CollectionView } from "./contracts.ts";

export interface CollectionSnapshot {
  readonly session: SessionMetadata;
  readonly directory: CollectionDirectory;
  readonly draft: CollectionView | null;
}

export class CollectionError extends Error {
  constructor(
    message: string,
    readonly status = 0,
    readonly outcomeUnknown = false,
  ) {
    super(message);
  }
}

function isRequestError(error: unknown): error is CollectionError | WorkspaceError | GrantError {
  return (
    error instanceof CollectionError ||
    error instanceof WorkspaceError ||
    error instanceof GrantError
  );
}

export function statusOf(error: unknown): number {
  return isRequestError(error) ? error.status : 0;
}

export function messageOf(error: unknown): string {
  return isRequestError(error) ? error.message : "采集服务暂不可用，请检查网络后重新读取。";
}

const base = (childId: string) => `/api/v1/children/${childId}`;
const invalid = (write = false) =>
  new CollectionError("采集服务响应无法核对，请重新读取。", 0, write);

const errors: Readonly<Record<number, string>> = {
  401: "会话已失效，请重新进入儿童工作区。",
  403: "当前儿童或识别采集用途没有有效授权。",
  404: "当前资源不可读取，请重新核对儿童或草稿。",
  409: "采集计划或草稿已变化，请核对当前状态。",
  410: "该计划版本已不可用，请重新查看采集计划。",
  422: "采集请求与当前资料不符，请重新读取。",
  429: "采集请求较频繁，请稍候重试。",
};

export async function collectionResponse(
  path: string,
  status: number,
  signal: AbortSignal,
  options: RequestInit = {},
) {
  const write = options.method !== undefined;
  const headers = new Headers(options.headers);
  headers.set("Accept", "application/json");
  let response: Response;
  try {
    response = await fetch(path, {
      ...options,
      headers,
      signal: AbortSignal.any([signal, AbortSignal.timeout(15_000)]),
      credentials: "same-origin",
      mode: "same-origin",
      cache: "no-store",
      redirect: "error",
    });
  } catch {
    throw new CollectionError("暂时无法连接采集服务，请检查网络后重试。", 0, write);
  }
  if (response.status !== status) {
    const unknown = response.ok || response.status === 408 || response.status >= 500;
    throw new CollectionError(
      errors[response.status] ?? "采集服务暂不可用。",
      response.status,
      write && unknown,
    );
  }
  return response;
}

export async function exchange<T, M extends ApiMeta>(
  path: string,
  status: number,
  guard: (data: unknown) => data is T,
  metaGuard: (meta: unknown) => meta is M,
  signal: AbortSignal,
  options: RequestInit = {},
) {
  const response = await collectionResponse(path, status, signal, options);
  const value: unknown = await response.json().catch(() => null);
  const requestId = response.headers.get("X-Request-ID");
  if (
    !isGrantReply(value, guard, metaGuard) ||
    (requestId !== null && requestId !== value.meta.requestId)
  )
    throw invalid(options.method !== undefined);
  return value;
}

export async function checkSession(
  childId: string,
  signal: AbortSignal,
  expectedSessionId?: string,
): Promise<SessionMetadata> {
  const { data, meta } = await readChildMode(
    AbortSignal.any([signal, AbortSignal.timeout(15_000)]),
  );
  if (expectedSessionId && !sameId(meta.sessionId, expectedSessionId))
    throw new CollectionError("会话已变化，请重新核对当前儿童。", 401);
  if (data && !sameId(data.childId, childId))
    throw new CollectionError("儿童模式已绑定另一位儿童，请由监护人重新选择。", 403);
  return meta;
}

async function readDraft(
  childId: string,
  consentId: string,
  signal: AbortSignal,
): Promise<CollectionView | null> {
  const cursors = new Set<string>();
  let cursor: string | null = null;
  do {
    const query = new URLSearchParams({ kind: "recognition" });
    if (cursor) query.set("cursor", cursor);
    const { data, meta } = await exchange(
      `${base(childId)}/collections?${query}`,
      200,
      (value): value is readonly CollectionView[] => isList(value, isCollection),
      isGrantPageMeta,
      signal,
    );
    if (data.some((item) => !sameId(item.childId, childId) || !sameId(item.consentId, consentId)))
      throw new CollectionError("当前儿童或采集授权已变化，请重新读取。", 403);
    const draft = data.find((item) => item.status === "draft");
    if (draft) return draft;
    cursor = meta.nextCursor;
    if (cursor && (cursors.has(cursor) || data.length === 0)) throw invalid();
    if (cursor) cursors.add(cursor);
  } while (cursor);
  return null;
}

export async function loadCollection(
  childId: string,
  signal: AbortSignal,
): Promise<CollectionSnapshot> {
  const started = await checkSession(childId, signal);
  const { data: directory } = await exchange(
    `${base(childId)}/collection-plans?kind=recognition`,
    200,
    isDirectory,
    isEmptyGrantMeta,
    signal,
  );
  if (!sameId(directory.childId, childId)) throw invalid();
  const draft = directory.consentId ? await readDraft(childId, directory.consentId, signal) : null;
  const session = await checkSession(childId, signal, started.sessionId);
  return { session, directory, draft };
}

export async function writeCollection(
  childId: string,
  operation: CollectionMutation,
  csrf: string,
  signal: AbortSignal,
): Promise<CollectionView> {
  const create = operation.action === "create";
  const { data, meta } = await exchange(
    create ? `${base(childId)}/collections` : `/api/v1/collections/${operation.draft.collectionId}`,
    create ? 201 : 200,
    isCollection,
    isGrantWriteMeta,
    signal,
    {
      method: create ? "POST" : "DELETE",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": csrf,
        "Idempotency-Key": operation.key,
      },
      body: JSON.stringify(
        create
          ? {
              kind: "recognition",
              collectionPlanVersionId: operation.planId,
              consentId: operation.consentId,
            }
          : { expectedRevision: operation.draft.revision },
      ),
    },
  );
  if (
    !sameId(data.childId, childId) ||
    !sameId(meta.operationId, operation.key) ||
    meta.revision !== data.revision
  )
    throw invalid(true);
  if (create) {
    if (
      !sameId(data.collectionPlanVersionId, operation.planId) ||
      !sameId(data.consentId, operation.consentId)
    )
      throw invalid(true);
  } else {
    const { draft } = operation;
    if (
      !sameId(data.collectionId, draft.collectionId) ||
      !sameId(data.collectionPlanVersionId, draft.collectionPlanVersionId) ||
      !sameId(data.consentId, draft.consentId) ||
      data.status !== "discarded" ||
      data.revision !== draft.revision + 1
    )
      throw invalid(true);
  }
  return data;
}
