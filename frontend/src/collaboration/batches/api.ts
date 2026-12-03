import {
  isList,
  isPositiveInteger,
  isRevision,
  isTimestamp,
  isUuid,
  nullable,
  sameId,
} from "../../grants/api/primitives.ts";
import { PlanError, request } from "../../plans/api.ts";
import { isDay, isPlan, object, type Plan } from "../../plans/contracts.ts";

type Snapshot = Omit<Plan, "withdrawalId">;

export interface Schedule {
  readonly version: number;
  readonly timezone: string;
  readonly effectiveAt: string;
  readonly coverageStart: string;
  readonly coverageEnd: string;
}

interface PreviewTarget {
  readonly childId: string;
  readonly nickname: string;
  readonly expectedRevision: number;
  readonly schedule: Schedule | null;
  readonly errorCode: string | null;
}

export interface Preview {
  readonly previewHash: string;
  readonly template: Snapshot;
  readonly groupId: string | null;
  readonly effectiveAt: string;
  readonly expectedRevisions: Readonly<Record<string, number>>;
  readonly targets: readonly PreviewTarget[];
}

interface Publication {
  readonly planVersionId: string;
  readonly version: number;
  readonly deliveryId: string;
  readonly effectiveAt: string;
  readonly scheduledCount: number;
}

interface Withdrawal {
  readonly withdrawalId: string;
  readonly planVersionId: string;
  readonly childId: string;
  readonly status: "queued" | "succeeded" | "failed";
  readonly effectiveAt: string;
  readonly withdrawnCount: number | null;
  readonly reason: string;
}

export type ResultState =
  | "pending"
  | "published"
  | "failed"
  | "withdrawing"
  | "withdrawn"
  | "withdrawal_failed"
  | "withdrawal_unknown";

export interface Result {
  readonly itemId: string;
  readonly childId: string | null;
  readonly nickname: string | null;
  readonly status: ResultState;
  readonly errorCode: string | null;
  readonly failureEventId?: string | null;
  readonly planVersionId: string | null;
  readonly publication: Publication | null;
  readonly withdrawal: Withdrawal | null;
}

interface Operation {
  readonly batchOperationId: string;
  readonly kind: "publish" | "retry" | "withdraw";
  readonly createdAt: string;
  readonly pending: boolean;
  readonly dispatchState: "scheduled" | "requires_resume" | "settled";
  readonly results: readonly Result[];
}

export interface Summary {
  readonly batchId: string;
  readonly orgId: string;
  readonly groupId: string | null;
  readonly createdAt: string;
  readonly effectiveAt: string;
  readonly revision: number;
}

export interface Detail extends Summary {
  readonly templateSnapshot: Snapshot | null;
  readonly targetChildIds: readonly string[];
  readonly status: "processing" | "completed" | "completed_with_errors" | "unknown";
  readonly results: readonly Result[];
  readonly operations: readonly Operation[];
}

interface Accepted {
  readonly batchId: string;
  readonly batchOperationId: string;
}

export interface Selection {
  readonly templatePlanVersionId: string;
  readonly targetChildIds: readonly string[];
  readonly groupId: string | null;
  readonly effectiveAt: string;
}

interface Action {
  readonly childIds: readonly string[];
  readonly expectedRevision: number;
}

export interface RetryPreview extends Action {
  readonly effectiveAt: string;
}

export type OperationBody =
  | (Selection & Pick<Preview, "expectedRevisions" | "previewHash">)
  | (Action & Pick<Preview, "previewHash">)
  | (Action & { readonly reason: string; readonly effectiveAt: string | null });

function invalid(): PlanError {
  return new PlanError("返回的计划、批次或操作内容未能核对。");
}

function text(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

function isSchedule(value: unknown): value is Schedule {
  return (
    object(value) &&
    isPositiveInteger(value.version) &&
    text(value.timezone) &&
    isTimestamp(value.effectiveAt) &&
    isDay(value.coverageStart) &&
    isDay(value.coverageEnd) &&
    value.coverageStart <= value.coverageEnd
  );
}

function isTarget(value: unknown): value is PreviewTarget {
  return (
    object(value) &&
    isUuid(value.childId) &&
    text(value.nickname) &&
    isRevision(value.expectedRevision) &&
    nullable(value.schedule, isSchedule) &&
    nullable(value.errorCode, text) &&
    (value.schedule === null) === (value.errorCode !== null)
  );
}

function isPreview(value: unknown): value is Preview {
  return (
    object(value) &&
    typeof value.previewHash === "string" &&
    /^[a-f0-9]{64}$/.test(value.previewHash) &&
    isPlan(value.template) &&
    nullable(value.groupId, isUuid) &&
    isTimestamp(value.effectiveAt) &&
    object(value.expectedRevisions) &&
    isList(value.targets, isTarget) &&
    value.targets.length > 0 &&
    Object.keys(value.expectedRevisions).length === value.targets.length &&
    new Set(value.targets.map(({ childId }) => childId)).size === value.targets.length &&
    value.targets.every(
      ({ childId, expectedRevision }) =>
        object(value.expectedRevisions) && value.expectedRevisions[childId] === expectedRevision,
    )
  );
}

function isPublication(value: unknown): value is Publication {
  return (
    object(value) &&
    isUuid(value.planVersionId) &&
    isPositiveInteger(value.version) &&
    isUuid(value.deliveryId) &&
    isTimestamp(value.effectiveAt) &&
    isRevision(value.scheduledCount)
  );
}

function isWithdrawal(value: unknown): value is Withdrawal {
  return (
    object(value) &&
    isUuid(value.withdrawalId) &&
    isUuid(value.planVersionId) &&
    isUuid(value.childId) &&
    isTimestamp(value.effectiveAt) &&
    text(value.reason) &&
    (value.status === "queued" || value.status === "succeeded" || value.status === "failed") &&
    (value.status === "succeeded"
      ? isRevision(value.withdrawnCount)
      : value.withdrawnCount === null)
  );
}

const withdrawalStatuses = {
  queued: "withdrawing",
  succeeded: "withdrawn",
  failed: "withdrawal_failed",
} as const;

const statuses: ReadonlySet<unknown> = new Set<ResultState>([
  "pending",
  "published",
  "failed",
  "withdrawing",
  "withdrawn",
  "withdrawal_failed",
  "withdrawal_unknown",
]);

function isResult(value: unknown): value is Result {
  return (
    object(value) &&
    isUuid(value.itemId) &&
    nullable(value.childId, isUuid) &&
    nullable(value.nickname, text) &&
    (value.childId === null) === (value.nickname === null) &&
    statuses.has(value.status) &&
    nullable(value.errorCode, text) &&
    (value.failureEventId === undefined ||
      value.failureEventId === null ||
      (isUuid(value.failureEventId) &&
        value.childId !== null &&
        (value.status === "failed" || value.status === "withdrawal_failed"))) &&
    nullable(value.planVersionId, isUuid) &&
    nullable(value.publication, isPublication) &&
    (value.publication === null ||
      (value.planVersionId !== null &&
        sameId(value.planVersionId, value.publication.planVersionId))) &&
    nullable(value.withdrawal, isWithdrawal) &&
    (value.withdrawal === null ||
      (value.childId !== null &&
        value.planVersionId !== null &&
        sameId(value.childId, value.withdrawal.childId) &&
        sameId(value.planVersionId, value.withdrawal.planVersionId) &&
        value.status === withdrawalStatuses[value.withdrawal.status]))
  );
}

function isOperation(value: unknown): value is Operation {
  return (
    object(value) &&
    isUuid(value.batchOperationId) &&
    isTimestamp(value.createdAt) &&
    (value.kind === "publish" || value.kind === "retry" || value.kind === "withdraw") &&
    (value.pending === true
      ? value.dispatchState === "scheduled" || value.dispatchState === "requires_resume"
      : value.pending === false && value.dispatchState === "settled") &&
    isList(value.results, isResult) &&
    value.pending === value.results.some((item) => item.status === "pending")
  );
}

function isSummary(value: unknown): value is Summary {
  return (
    object(value) &&
    isUuid(value.batchId) &&
    isUuid(value.orgId) &&
    nullable(value.groupId, isUuid) &&
    isTimestamp(value.createdAt) &&
    isTimestamp(value.effectiveAt) &&
    isPositiveInteger(value.revision)
  );
}

function isDetail(value: unknown): value is Detail {
  return (
    isSummary(value) &&
    object(value) &&
    nullable(value.templateSnapshot, isPlan) &&
    isList(value.targetChildIds, isUuid) &&
    (value.status === "processing" ||
      value.status === "completed" ||
      value.status === "completed_with_errors" ||
      value.status === "unknown") &&
    isList(value.results, isResult) &&
    isList(value.operations, isOperation)
  );
}

function isAccepted(value: unknown): value is Accepted {
  return object(value) && isUuid(value.batchId) && isUuid(value.batchOperationId);
}

export async function historyPage(
  orgId: string,
  groupId: string | null,
  cursor: string | null,
  signal: AbortSignal,
) {
  const query = new URLSearchParams({ limit: "20" });
  if (groupId) query.set("groupId", groupId);
  if (cursor) query.set("cursor", cursor);
  const { data, meta } = await request(`/plan-batches?${query}`, orgId, signal);
  if (
    !isList(data, isSummary) ||
    data.some((item) => !sameId(item.orgId, orgId) || (groupId && item.groupId !== groupId)) ||
    (meta.nextCursor === cursor && cursor !== null)
  )
    throw invalid();
  return { batches: data, next: meta.nextCursor };
}

export async function readBatch(
  orgId: string,
  batchId: string,
  signal: AbortSignal,
): Promise<Detail> {
  const { data, meta } = await request(`/plan-batches/${batchId}`, orgId, signal);
  if (
    !isDetail(data) ||
    !sameId(data.orgId, orgId) ||
    !sameId(data.batchId, batchId) ||
    data.revision !== meta.revision
  )
    throw invalid();
  return data;
}

export interface WriteContext {
  readonly orgId: string;
  readonly csrf: string;
  readonly signal: AbortSignal;
}

function post<T extends object>(
  source: WriteContext,
  path: string,
  body: T,
  expected: number,
  key?: string,
) {
  const headers = new Headers({ "Content-Type": "application/json", "X-CSRF-Token": source.csrf });
  if (key) headers.set("Idempotency-Key", key);
  return request(
    path,
    source.orgId,
    source.signal,
    { method: "POST", headers, body: JSON.stringify(body) },
    expected,
  );
}

export async function preview(
  context: WriteContext,
  body: Selection | RetryPreview,
  key: string,
  batchId?: string,
): Promise<Preview> {
  const path = batchId ? `/plan-batches/${batchId}/retry-preview` : "/plan-batches/preview";
  const { data, meta } = await post(context, path, body, 200, key);
  const ids = "targetChildIds" in body ? body.targetChildIds : body.childIds;
  if (
    !isPreview(data) ||
    meta.operationId !== key ||
    Date.parse(data.effectiveAt) !== Date.parse(body.effectiveAt) ||
    ids.length !== data.targets.length ||
    data.targets.some((item) => !ids.includes(item.childId))
  )
    throw invalid();
  if (
    "templatePlanVersionId" in body &&
    (body.templatePlanVersionId !== data.template.planVersionId || body.groupId !== data.groupId)
  )
    throw invalid();
  return data;
}

export async function submit(
  context: WriteContext,
  path: string,
  body: OperationBody,
  key: string,
): Promise<Accepted> {
  const { data, meta } = await post(context, path, body, 202, key);
  if (!isAccepted(data) || meta.operationId !== key) throw invalid();
  return data;
}

export async function resume(
  context: WriteContext,
  batchId: string,
  operationId: string,
): Promise<void> {
  const path = `/plan-batches/${batchId}/operations/${operationId}/resume`;
  const { data } = await post(context, path, {}, 202);
  if (!isAccepted(data) || data.batchId !== batchId || data.batchOperationId !== operationId)
    throw invalid();
}
