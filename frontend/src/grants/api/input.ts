import type { GrantPageOptions, GrantTarget, SaveGrant } from "./contracts.ts";
import { invalidInput } from "./errors.ts";
import {
  isConsentPurpose,
  isCursor,
  isGrantScope,
  isList,
  isObject,
  isRevision,
  isSubjectType,
  isTimestamp,
  isUuid,
  onlyKeys,
  sameId,
  unique,
} from "./primitives.ts";

const baseKeys = ["childId", "expectedGuardianId", "signal"];
const targetKeys = [...baseKeys, "subjectType", "subjectId", "orgId"];

function common(options: GrantPageOptions): boolean {
  return (
    isObject(options) &&
    isUuid(options.childId) &&
    (options.expectedGuardianId === undefined || isUuid(options.expectedGuardianId)) &&
    (options.signal === undefined || options.signal instanceof AbortSignal)
  );
}

export function target(options: GrantTarget, additional: readonly string[] = []): GrantTarget {
  if (
    !common(options) ||
    !onlyKeys(options, [...targetKeys, ...additional]) ||
    !isSubjectType(options.subjectType) ||
    !isUuid(options.subjectId) ||
    (options.orgId !== undefined && options.orgId !== null && !isUuid(options.orgId)) ||
    (options.subjectType === "organization" &&
      options.orgId != null &&
      !sameId(options.orgId, options.subjectId))
  )
    throw invalidInput();
  return {
    childId: options.childId.toLowerCase(),
    subjectType: options.subjectType,
    subjectId: options.subjectId.toLowerCase(),
    orgId:
      options.subjectType === "organization"
        ? options.subjectId.toLowerCase()
        : (options.orgId?.toLowerCase() ?? null),
    expectedGuardianId: options.expectedGuardianId?.toLowerCase(),
    signal: options.signal,
  };
}

export function pageOptions(options: GrantPageOptions) {
  if (
    !common(options) ||
    !onlyKeys(options, [...baseKeys, "limit", "cursor"]) ||
    (options.limit !== undefined &&
      (!Number.isSafeInteger(options.limit) || options.limit < 1 || options.limit > 100)) ||
    (options.cursor !== undefined && !isCursor(options.cursor))
  )
    throw invalidInput();
  return {
    childId: options.childId.toLowerCase(),
    expectedGuardianId: options.expectedGuardianId?.toLowerCase(),
    signal: options.signal,
    limit: options.limit ?? 20,
    cursor: options.cursor,
  };
}

export function isSaveGrant(value: unknown): value is SaveGrant {
  return (
    isObject(value) &&
    onlyKeys(value, [
      "subjectType",
      "scopes",
      "purposes",
      "consentId",
      "expiresAt",
      "status",
      "expectedRevision",
      "orgId",
      "confirmPlanWrite",
      "confirmAssessmentWrite",
    ]) &&
    "subjectType" in value &&
    isSubjectType(value.subjectType) &&
    "scopes" in value &&
    isList(value.scopes, isGrantScope) &&
    value.scopes.length > 0 &&
    unique(value.scopes) &&
    "purposes" in value &&
    isList(value.purposes, isConsentPurpose) &&
    value.purposes.includes("service") &&
    unique(value.purposes) &&
    "consentId" in value &&
    isUuid(value.consentId) &&
    "expiresAt" in value &&
    isTimestamp(value.expiresAt) &&
    "status" in value &&
    (value.status === "configured" || value.status === "active" || value.status === "revoked") &&
    "expectedRevision" in value &&
    isRevision(value.expectedRevision) &&
    value.expectedRevision < Number.MAX_SAFE_INTEGER &&
    (!("orgId" in value) ||
      value.orgId === undefined ||
      value.orgId === null ||
      isUuid(value.orgId)) &&
    (!("confirmPlanWrite" in value) ||
      value.confirmPlanWrite === undefined ||
      typeof value.confirmPlanWrite === "boolean") &&
    (!("confirmAssessmentWrite" in value) ||
      value.confirmAssessmentWrite === undefined ||
      typeof value.confirmAssessmentWrite === "boolean")
  );
}

export function submittedGrant(value: SaveGrant): SaveGrant {
  if (!isSaveGrant(value))
    throw invalidInput("请选择至少一项范围和基础服务用途，并核对同意、期限及当前版本。");
  return {
    subjectType: value.subjectType,
    scopes: [...value.scopes],
    purposes: [...value.purposes],
    consentId: value.consentId.toLowerCase(),
    expiresAt: value.expiresAt,
    status: value.status,
    expectedRevision: value.expectedRevision,
    orgId: value.orgId?.toLowerCase() ?? null,
    confirmPlanWrite: value.confirmPlanWrite ?? false,
    confirmAssessmentWrite: value.confirmAssessmentWrite || undefined,
  };
}

export function writeHeaders(key: string, csrf: string): Headers {
  if (!isUuid(key) || typeof csrf !== "string" || !/^[\x21-\x7e]+$/.test(csrf))
    throw invalidInput("缺少稳定的原操作 UUID 或当前会话的真实验证信息，请重新读取账号。");
  return new Headers({
    Accept: "application/json",
    "Content-Type": "application/json",
    "Idempotency-Key": key.toLowerCase(),
    "X-CSRF-Token": csrf,
  });
}
