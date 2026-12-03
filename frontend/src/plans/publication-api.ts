import { isRevision, isTimestamp, isUuid } from "../grants/api/primitives.ts";
import { PlanError, request } from "./api.ts";
import { isDay, isTask, object, plannedMinutes } from "./contracts.ts";
import type { Plan, PlanTask, Scope } from "./contracts.ts";

export interface ServerPreview {
  readonly planId: string;
  readonly draftVersionId: string;
  readonly childId: string;
  readonly nickname: string;
  readonly revision: number;
  readonly nextVersion: number;
  readonly timezone: string;
  readonly today: string;
  readonly effectiveDate: string;
  readonly allowedEffectiveDates?: readonly string[];
  readonly effectiveAt: string;
  readonly coverageStart: string;
  readonly coverageEnd: string;
  readonly weeklyMinutes: number;
  readonly tasks: readonly PlanTask[];
  readonly previewHash: string;
}

export interface PublicationReceipt {
  readonly planVersionId: string;
  readonly version: number;
  readonly deliveryId: string;
  readonly effectiveAt: string;
  readonly scheduledCount: number;
}

export interface DeliveryReceipt {
  readonly deliveryId: string;
  readonly childId: string;
  readonly planVersionId: string;
  readonly state: "pending" | "delivered" | "acknowledged" | "failed";
  readonly deliveredAt: string | null;
  readonly acknowledgedAt: string | null;
}

export interface PublishOperation {
  readonly operationId: string;
  readonly preview: ServerPreview;
}

export function nextPlanDay(today: string): string {
  return new Date(Date.parse(`${today}T00:00:00Z`) + 86400000).toISOString().slice(0, 10);
}

function matchesDates(value: unknown, today: string, selected: string): boolean {
  const allowed = [today, nextPlanDay(today)];
  if (!allowed.includes(selected)) return false;
  if (value === undefined) return true;
  return (
    Array.isArray(value) &&
    value.length >= 1 &&
    value.length <= allowed.length &&
    value.every((day) => typeof day === "string" && allowed.includes(day)) &&
    new Set(value).size === value.length &&
    value.includes(selected)
  );
}

function isPreview(value: unknown): value is ServerPreview {
  return (
    object(value) &&
    isUuid(value.planId) &&
    isUuid(value.draftVersionId) &&
    isUuid(value.childId) &&
    typeof value.nickname === "string" &&
    typeof value.timezone === "string" &&
    isRevision(value.revision) &&
    isRevision(value.nextVersion) &&
    isDay(value.today) &&
    isDay(value.effectiveDate) &&
    matchesDates(value.allowedEffectiveDates, value.today, value.effectiveDate) &&
    isTimestamp(value.effectiveAt) &&
    isDay(value.coverageStart) &&
    isDay(value.coverageEnd) &&
    value.coverageStart <= value.coverageEnd &&
    typeof value.previewHash === "string" &&
    /^[a-f0-9]{64}$/.test(value.previewHash) &&
    Array.isArray(value.tasks) &&
    value.tasks.every(isTask) &&
    value.tasks.length > 0 &&
    value.weeklyMinutes === plannedMinutes(value.tasks)
  );
}

function isPublication(value: unknown): value is PublicationReceipt {
  return (
    object(value) &&
    isUuid(value.planVersionId) &&
    isUuid(value.deliveryId) &&
    isRevision(value.version) &&
    isTimestamp(value.effectiveAt) &&
    typeof value.scheduledCount === "number" &&
    Number.isSafeInteger(value.scheduledCount) &&
    value.scheduledCount >= 0
  );
}

function isDelivery(value: unknown): value is DeliveryReceipt {
  return (
    object(value) &&
    isUuid(value.deliveryId) &&
    isUuid(value.childId) &&
    isUuid(value.planVersionId) &&
    (value.state === "pending" ||
      value.state === "delivered" ||
      value.state === "acknowledged" ||
      value.state === "failed") &&
    (value.deliveredAt === null || isTimestamp(value.deliveredAt)) &&
    (value.acknowledgedAt === null || isTimestamp(value.acknowledgedAt))
  );
}

export async function previewPublication(
  scope: Scope,
  plan: Plan,
  signal: AbortSignal,
  day?: string,
): Promise<ServerPreview> {
  const query = day === undefined ? "" : `?${new URLSearchParams({ effectiveDate: day })}`;
  const result = await request(
    `/plans/${plan.planId}/publish-preview${query}`,
    scope.organizationId,
    signal,
  );
  if (
    !isPreview(result.data) ||
    result.data.planId !== plan.planId ||
    result.data.childId !== scope.childId ||
    result.data.draftVersionId !== plan.planVersionId ||
    result.data.revision !== plan.revision ||
    (day !== undefined && result.data.effectiveDate !== day)
  ) {
    throw new PlanError("草稿已更新，请重新读取后再核对发布预览。", 409);
  }
  return result.data;
}

export async function publishPlan(
  scope: Scope,
  operation: PublishOperation,
  csrf: string,
  signal: AbortSignal,
): Promise<PublicationReceipt> {
  const { preview, operationId } = operation;
  const result = await request(
    `/plans/${preview.planId}/publish`,
    scope.organizationId,
    signal,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "Idempotency-Key": operationId,
        "X-CSRF-Token": csrf,
      },
      body: JSON.stringify({
        expectedRevision: preview.revision,
        effectiveAt: preview.effectiveAt,
        previewHash: preview.previewHash,
      }),
    },
    201,
  );
  if (
    !isPublication(result.data) ||
    result.meta.operationId !== operationId ||
    result.data.version !== preview.nextVersion ||
    Date.parse(result.data.effectiveAt) !== Date.parse(preview.effectiveAt)
  ) {
    throw new PlanError("未能核对原发布结果，请重试原提交。");
  }
  return result.data;
}

export async function planDelivery(
  scope: Scope,
  deliveryId: string,
  planVersionId: string,
  signal: AbortSignal,
): Promise<DeliveryReceipt> {
  const result = await request(`/plan-deliveries/${deliveryId}`, scope.organizationId, signal);
  if (
    !isDelivery(result.data) ||
    result.data.deliveryId !== deliveryId ||
    result.data.planVersionId !== planVersionId ||
    result.data.childId !== scope.childId
  ) {
    throw new PlanError("投递回执和当前计划不一致。");
  }
  return result.data;
}
