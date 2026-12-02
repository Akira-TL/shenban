import { isRevision, isTimestamp, isUuid } from "../../grants/api/primitives.ts";
import { PlanError, request } from "../api.ts";
import { object } from "../contracts.ts";
import type { Scope } from "../contracts.ts";

export interface WithdrawalOperation {
  readonly operationId: string;
  readonly body: {
    readonly effectiveAt: string;
    readonly reason: string;
    readonly expectedRevision: number;
  };
}

export interface WithdrawalReceipt {
  readonly withdrawalId: string;
  readonly planVersionId: string;
  readonly childId: string;
  readonly status: "queued" | "succeeded" | "failed";
  readonly effectiveAt: string;
  readonly reason: string;
  readonly withdrawnCount: number | null;
  readonly failureCode: "AUTHORITY_CHANGED" | "WITHDRAWAL_FAILED" | null;
}

export function validWithdrawalReason(reason: string): boolean {
  const length = [...reason.trim()].length;
  return length >= 1 && length <= 500 && !reason.includes("\u0000");
}

function isReceipt(value: unknown): value is WithdrawalReceipt {
  return (
    object(value) &&
    isUuid(value.withdrawalId) &&
    isUuid(value.planVersionId) &&
    isUuid(value.childId) &&
    (value.status === "queued" || value.status === "succeeded" || value.status === "failed") &&
    isTimestamp(value.effectiveAt) &&
    typeof value.reason === "string" &&
    validWithdrawalReason(value.reason) &&
    (value.withdrawnCount === null || isRevision(value.withdrawnCount)) &&
    (value.failureCode === null ||
      value.failureCode === "AUTHORITY_CHANGED" ||
      value.failureCode === "WITHDRAWAL_FAILED")
  );
}

export async function submitWithdrawal(
  scope: Scope,
  planVersionId: string,
  operation: WithdrawalOperation,
  csrf: string,
  signal: AbortSignal,
): Promise<string> {
  const result = await request(
    `/plan-versions/${planVersionId}/withdraw`,
    scope.organizationId,
    signal,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "Idempotency-Key": operation.operationId,
        "X-CSRF-Token": csrf,
      },
      body: JSON.stringify(operation.body),
    },
    202,
  );
  if (
    !object(result.data) ||
    !isUuid(result.data.withdrawalId) ||
    result.meta.operationId !== operation.operationId
  ) {
    throw new PlanError("未能核对撤回提交结果，请重试原提交。");
  }
  return result.data.withdrawalId;
}

export async function readWithdrawal(
  scope: Scope,
  planVersionId: string,
  withdrawalId: string,
  signal: AbortSignal,
): Promise<WithdrawalReceipt> {
  const result = await request(`/plan-withdrawals/${withdrawalId}`, scope.organizationId, signal);
  if (
    !isReceipt(result.data) ||
    result.data.withdrawalId !== withdrawalId ||
    result.data.planVersionId !== planVersionId ||
    result.data.childId !== scope.childId
  ) {
    throw new PlanError("撤回回执与所选儿童或计划版本无法核对。");
  }
  return result.data;
}
