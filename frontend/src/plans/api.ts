import { isErrorResponse } from "../account/contracts.ts";
import { isChildSummary, isContext, isPageMeta, isPlan, isResource, object } from "./contracts.ts";
import type {
  ChildSummary,
  PageMeta,
  PendingSave,
  Plan,
  PlanPage,
  ResourceChoice,
  Scope,
  TrainingResource,
} from "./contracts.ts";

export class PlanError extends Error {
  readonly status: number;
  readonly code: string | null;

  constructor(message: string, status = 0, code: string | null = null) {
    super(message);
    this.name = "PlanError";
    this.status = status;
    this.code = code;
  }
}

interface Reply {
  readonly data: unknown;
  readonly meta: PageMeta & Record<string, unknown>;
}

export async function request(
  path: string,
  organizationId: string | null,
  signal: AbortSignal,
  options: RequestInit = {},
  expectedStatus = 200,
): Promise<Reply> {
  const headers = new Headers(options.headers);
  headers.set("Accept", "application/json");
  if (organizationId) headers.set("X-Organization-ID", organizationId);
  let response: Response;
  try {
    response = await fetch(`/api/v1${path}`, {
      ...options,
      headers,
      credentials: "same-origin",
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.any([signal, AbortSignal.timeout(15000)]),
    });
  } catch {
    throw new PlanError("暂时无法连接服务，请重新核对。");
  }
  let value: unknown;
  try {
    value = await response.json();
  } catch {
    throw new PlanError("未收到完整结果，请重试原操作。", response.ok ? 0 : response.status);
  }
  if (!response.ok) {
    const error = isErrorResponse(value) ? value.error : null;
    throw new PlanError(
      error?.message ?? "服务暂时无法处理该请求。",
      response.status,
      error && error.requestId === response.headers.get("X-Request-ID") ? error.code : null,
    );
  }
  if (
    response.status !== expectedStatus ||
    !object(value) ||
    !object(value.meta) ||
    !isPageMeta(value.meta) ||
    response.headers.get("X-Request-ID") !== value.meta.requestId ||
    !("data" in value)
  ) {
    throw new PlanError("服务返回的结果不完整，请重新核对。");
  }
  return { data: value.data, meta: value.meta };
}

export async function childPage(
  organizationId: string | null,
  search: string,
  cursor: string | null,
  signal: AbortSignal,
): Promise<{ readonly children: readonly ChildSummary[]; readonly nextCursor: string | null }> {
  const query = new URLSearchParams({ q: search, limit: "20" });
  if (cursor) query.set("cursor", cursor);
  const response = await request(`/children?${query}`, organizationId, signal);
  if (!Array.isArray(response.data) || !response.data.every(isChildSummary)) {
    throw new PlanError("儿童目录暂时无法核对。");
  }
  return { children: response.data, nextCursor: response.meta.nextCursor };
}

export async function childDetail(scope: Scope, signal: AbortSignal): Promise<ChildSummary> {
  const response = await request(`/children/${scope.childId}`, scope.organizationId, signal);
  if (!isChildSummary(response.data) || response.data.childId !== scope.childId) {
    throw new PlanError("档案与所选儿童不一致。");
  }
  return response.data;
}

export async function listChildren(
  organizationId: string | null,
  signal: AbortSignal,
): Promise<readonly ChildSummary[]> {
  const results = new Map<string, ChildSummary>();
  const seen = new Set<string>();
  let cursor: string | null = null;
  do {
    const page = await childPage(organizationId, "", cursor, signal);
    for (const child of page.children) results.set(child.childId, child);
    cursor = advanceCursor(page.nextCursor, seen);
  } while (cursor);
  return Array.from(results.values());
}

function advanceCursor(cursor: string | null, seen: Set<string>): string | null {
  if (cursor && seen.has(cursor)) throw new PlanError("无法继续读取列表，请刷新后重试。");
  if (cursor) seen.add(cursor);
  return cursor;
}

export async function listPlans(scope: Scope, signal: AbortSignal): Promise<PlanPage> {
  const plans: Plan[] = [];
  const seen = new Set<string>();
  let cursor: string | null = null;
  let context: PlanPage["context"] | null = null;
  do {
    const query = new URLSearchParams({ limit: "50" });
    if (cursor) query.set("cursor", cursor);
    const page = await request(
      `/children/${scope.childId}/plans?${query}`,
      scope.organizationId,
      signal,
    );
    if (
      !isContext(page.meta.context) ||
      page.meta.context.childId !== scope.childId ||
      !Array.isArray(page.data) ||
      !page.data.every(isPlan) ||
      page.data.some((plan) => plan.childId !== scope.childId)
    ) {
      throw new PlanError("计划与所选儿童不一致，请重新读取。");
    }
    context = page.meta.context;
    plans.push(...page.data.map((plan) => ({ ...plan, withdrawalId: plan.withdrawalId ?? null })));
    cursor = advanceCursor(page.meta.nextCursor, seen);
  } while (cursor);
  return { context, plans };
}

export async function listResources(
  type: TrainingResource,
  signal: AbortSignal,
): Promise<readonly ResourceChoice[]> {
  const choices: ResourceChoice[] = [];
  const seen = new Set<string>();
  let cursor: string | null = null;
  do {
    const query = new URLSearchParams({ type, locale: "zh-cn", limit: "50" });
    if (cursor) query.set("cursor", cursor);
    const page = await request(`/contents?${query}`, null, signal);
    if (
      !Array.isArray(page.data) ||
      !page.data.every(isResource) ||
      page.data.some((entry) => entry.type !== type)
    ) {
      throw new PlanError("训练资源目录暂时无法核对。");
    }
    choices.push(
      ...page.data.filter((entry) => entry.available && entry.completionPolicy !== null),
    );
    cursor = advanceCursor(page.meta.nextCursor, seen);
  } while (cursor);
  return choices;
}

export async function readResource(
  versionId: string,
  signal: AbortSignal,
): Promise<ResourceChoice> {
  const response = await request(`/contents/${versionId}`, null, signal);
  if (!isResource(response.data) || response.data.versionId !== versionId) {
    throw new PlanError("训练资源与已有版本不一致。");
  }
  return response.data;
}

export async function savePlan(
  operation: PendingSave,
  csrfToken: string,
  signal: AbortSignal,
): Promise<Plan> {
  const creating = operation.planId === null;
  const path = creating
    ? `/children/${operation.childId}/plans`
    : `/plans/${operation.planId}/draft`;
  const response = await request(
    path,
    operation.organizationId,
    signal,
    {
      method: creating ? "POST" : "PUT",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": csrfToken,
        "Idempotency-Key": operation.operationId,
      },
      body: JSON.stringify(operation.body),
    },
    creating ? 201 : 200,
  );
  if (
    !isPlan(response.data) ||
    response.data.childId !== operation.childId ||
    response.data.status !== "draft" ||
    (!creating && response.data.planId !== operation.planId) ||
    response.meta.operationId !== operation.operationId
  ) {
    throw new PlanError("未能核对原提交结果，请重试原操作。");
  }
  return { ...response.data, withdrawalId: response.data.withdrawalId ?? null };
}
