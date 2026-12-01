import type {
  ApiMeta,
  ApiResponse,
  AssignmentRule,
  CreatedMemberInvitation,
  CreateMemberInvitationBody,
  DataOrigin,
  MemberInvitation,
  MemberInvitationContext,
  MemberInvitationErrorDetails,
  MemberInvitationErrorField,
  MemberInvitationFieldError,
  MemberInvitationOperation,
  MemberPolicy,
  MemberRole,
} from "./contracts.ts";

function isObject(value: unknown): value is object {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function onlyKeys(value: object, keys: readonly string[]): boolean {
  return Object.keys(value).every((key) => keys.includes(key));
}

export function isUuid(value: unknown): value is string {
  return (
    typeof value === "string" &&
    value.length === 36 &&
    /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value)
  );
}

export function normalizedText(value: string): string {
  return value.trim().normalize("NFC");
}

function isText(value: unknown): value is string {
  return (
    typeof value === "string" &&
    value.length > 0 &&
    value === normalizedText(value) &&
    !/\p{C}/u.test(value)
  );
}

function isInputText(value: unknown, maximum?: number): value is string {
  return (
    typeof value === "string" &&
    (maximum === undefined || [...value].length <= maximum) &&
    isText(normalizedText(value))
  );
}

function isPositiveInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value > 0;
}

function nullable<T>(value: unknown, guard: (value: unknown) => value is T): value is T | null {
  return value === null || guard(value);
}

function isList<T>(value: unknown, guard: (value: unknown) => value is T): value is readonly T[] {
  return Array.isArray(value) && value.every((item: unknown) => guard(item));
}

function unique(values: readonly string[]): boolean {
  return new Set(values).size === values.length;
}

export function sameSet(left: readonly string[], right: readonly string[]): boolean {
  const expected = new Set(right);
  return new Set(left).size === expected.size && left.every((value) => expected.has(value));
}

function isOrigin(value: unknown): value is DataOrigin {
  return value === "synthetic" || value === "real";
}

function isRole(value: unknown): value is MemberRole {
  return (
    value === "therapist" ||
    value === "collaborator" ||
    value === "teacher" ||
    value === "algorithm" ||
    value === "annotator" ||
    value === "support" ||
    value === "reviewer" ||
    value === "release_executor" ||
    value === "admin"
  );
}

function timestamp(value: unknown): bigint | null {
  if (typeof value !== "string") return null;
  const parts =
    /^(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,6}))?(Z|[+-]\d{2}:\d{2})$/.exec(value);
  if (!parts || parts[0] !== value) return null;
  const [, date, hour, minute, second, fraction, zone] = parts;
  if (!date || !zone || Number(date.slice(0, 4)) < 1) return null;
  const calendar = new Date(`${date}T00:00:00Z`);
  if (
    !Number.isFinite(calendar.getTime()) ||
    calendar.toISOString().slice(0, 10) !== date ||
    Number(hour) > 23 ||
    Number(minute) > 59 ||
    Number(second) > 59 ||
    (zone !== "Z" && (Number(zone.slice(1, 3)) > 23 || Number(zone.slice(4)) > 59))
  )
    return null;
  const seconds = Date.parse(`${date}T${hour}:${minute}:${second}${zone}`);
  return Number.isFinite(seconds)
    ? BigInt(seconds) * 1000n + BigInt((fraction ?? "").padEnd(6, "0"))
    : null;
}

function isTimestamp(value: unknown): value is string {
  return timestamp(value) !== null;
}

export function sameInstant(left: string, right: string): boolean {
  const first = timestamp(left);
  return first !== null && first === timestamp(right);
}

export function noLaterThan(left: string, right: string): boolean {
  const first = timestamp(left);
  const second = timestamp(right);
  return first !== null && second !== null && first <= second;
}

function isAction(value: unknown): value is string {
  return isText(value) && !value.includes("*");
}

function isActions(value: unknown): value is readonly string[] {
  return isList(value, isAction) && unique(value);
}

const bodyKeys = ["inviteeContact", "name", "role", "resourceIds", "actions", "expiresAt"];

export function isCreateMemberInvitationBody(value: unknown): value is CreateMemberInvitationBody {
  return (
    isObject(value) &&
    onlyKeys(value, bodyKeys) &&
    "inviteeContact" in value &&
    isInputText(value.inviteeContact, 256) &&
    "name" in value &&
    isInputText(value.name, 30) &&
    "role" in value &&
    isRole(value.role) &&
    "resourceIds" in value &&
    isList(value.resourceIds, isUuid) &&
    value.resourceIds.length > 0 &&
    "actions" in value &&
    isList(value.actions, (action): action is string => {
      return isInputText(action) && !normalizedText(action).includes("*");
    }) &&
    "expiresAt" in value &&
    isTimestamp(value.expiresAt)
  );
}

function isRule(value: unknown): value is AssignmentRule {
  return (
    isObject(value) &&
    "role" in value &&
    isRole(value.role) &&
    "actions" in value &&
    isActions(value.actions) &&
    "maximumDurationSeconds" in value &&
    nullable(value.maximumDurationSeconds, isPositiveInteger)
  );
}

function isPolicy(value: unknown): value is MemberPolicy {
  return (
    isObject(value) &&
    "available" in value &&
    typeof value.available === "boolean" &&
    "orgId" in value &&
    isUuid(value.orgId) &&
    "dataOrigin" in value &&
    isOrigin(value.dataOrigin) &&
    "policyVersion" in value &&
    nullable(value.policyVersion, isText) &&
    "provisional" in value &&
    typeof value.provisional === "boolean" &&
    "approvalRef" in value &&
    nullable(value.approvalRef, isText) &&
    "approvedAt" in value &&
    nullable(value.approvedAt, isTimestamp) &&
    "invitationLifetimeSeconds" in value &&
    nullable(value.invitationLifetimeSeconds, isPositiveInteger) &&
    "rules" in value &&
    isList(value.rules, isRule) &&
    unique(value.rules.map((rule) => rule.role)) &&
    "reason" in value &&
    nullable(value.reason, isText) &&
    (!value.available ||
      (isText(value.policyVersion) &&
        (value.dataOrigin !== "real" ||
          (!value.provisional && isText(value.approvalRef) && isTimestamp(value.approvedAt)))))
  );
}

export function isMemberInvitationContext(value: unknown): value is MemberInvitationContext {
  return (
    isObject(value) &&
    "orgId" in value &&
    isUuid(value.orgId) &&
    "membershipId" in value &&
    isUuid(value.membershipId) &&
    "membershipRevision" in value &&
    isPositiveInteger(value.membershipRevision) &&
    "policy" in value &&
    isPolicy(value.policy) &&
    value.orgId.toLowerCase() === value.policy.orgId.toLowerCase() &&
    "resourceIds" in value &&
    isList(value.resourceIds, isUuid) &&
    unique(value.resourceIds.map((id) => id.toLowerCase()))
  );
}

const invitationKeys = [
  "invitationId",
  "inviterId",
  "inviteeIdentityHash",
  "targetType",
  "targetId",
  "name",
  "role",
  "scopes",
  "resourceIds",
  "expiresAt",
  "memberExpiresAt",
  "acceptedBy",
  "membershipId",
  "status",
  "revision",
  "policyVersion",
  "createdAt",
  "updatedAt",
  "dataOrigin",
];

function isInvitation(value: unknown): value is MemberInvitation {
  return (
    isObject(value) &&
    "invitationId" in value &&
    isUuid(value.invitationId) &&
    "inviterId" in value &&
    isUuid(value.inviterId) &&
    "inviteeIdentityHash" in value &&
    isText(value.inviteeIdentityHash) &&
    "targetType" in value &&
    value.targetType === "organization" &&
    "targetId" in value &&
    isUuid(value.targetId) &&
    "name" in value &&
    isText(value.name) &&
    [...value.name].length <= 30 &&
    "role" in value &&
    isRole(value.role) &&
    "scopes" in value &&
    isActions(value.scopes) &&
    "resourceIds" in value &&
    isList(value.resourceIds, isUuid) &&
    value.resourceIds.length > 0 &&
    unique(value.resourceIds.map((id) => id.toLowerCase())) &&
    "expiresAt" in value &&
    isTimestamp(value.expiresAt) &&
    "memberExpiresAt" in value &&
    isTimestamp(value.memberExpiresAt) &&
    noLaterThan(value.expiresAt, value.memberExpiresAt) &&
    "acceptedBy" in value &&
    nullable(value.acceptedBy, isUuid) &&
    "membershipId" in value &&
    nullable(value.membershipId, isUuid) &&
    "status" in value &&
    (value.status === "invited" ||
      value.status === "accepted" ||
      value.status === "expired" ||
      value.status === "revoked") &&
    "revision" in value &&
    isPositiveInteger(value.revision) &&
    (value.status === "accepted"
      ? value.acceptedBy !== null && value.membershipId !== null && value.revision > 1
      : value.acceptedBy === null && value.membershipId === null) &&
    "policyVersion" in value &&
    isText(value.policyVersion) &&
    "createdAt" in value &&
    isTimestamp(value.createdAt) &&
    "updatedAt" in value &&
    isTimestamp(value.updatedAt) &&
    noLaterThan(value.createdAt, value.updatedAt) &&
    noLaterThan(value.createdAt, value.expiresAt) &&
    "dataOrigin" in value &&
    isOrigin(value.dataOrigin)
  );
}

export function isMemberInvitation(value: unknown): value is MemberInvitation {
  return isInvitation(value) && onlyKeys(value, invitationKeys);
}

export function isInvitationCreationSnapshot(value: MemberInvitation): boolean {
  return (
    value.status === "invited" &&
    value.revision === 1 &&
    value.acceptedBy === null &&
    value.membershipId === null &&
    sameInstant(value.createdAt, value.updatedAt)
  );
}

function isAcceptancePath(value: unknown, invitationId: string): value is string {
  if (typeof value !== "string") return false;
  const match =
    /^\/invitations\/accept#invitationId=([0-9a-f-]{36})&token=([A-Za-z0-9_-]{32,128})$/.exec(
      value,
    );
  return match !== null && match[0] === value && match[1] === invitationId;
}

export function isCreatedMemberInvitation(value: unknown): value is CreatedMemberInvitation {
  if (
    !isInvitation(value) ||
    !onlyKeys(value, [...invitationKeys, "acceptancePath", "deliveryStatus"]) ||
    !isInvitationCreationSnapshot(value) ||
    !("acceptancePath" in value) ||
    !("deliveryStatus" in value)
  )
    return false;
  return (
    (value.deliveryStatus === "not_sent" ||
      value.deliveryStatus === "delivered" ||
      value.deliveryStatus === "unknown") &&
    (value.acceptancePath === null ||
      (value.deliveryStatus === "not_sent" &&
        value.dataOrigin === "synthetic" &&
        isAcceptancePath(value.acceptancePath, value.invitationId)))
  );
}

export function isMemberInvitationOperation(value: unknown): value is MemberInvitationOperation {
  return (
    isObject(value) &&
    onlyKeys(value, ["operationId", "orgId", "status", "result"]) &&
    "operationId" in value &&
    isUuid(value.operationId) &&
    "orgId" in value &&
    isUuid(value.orgId) &&
    "status" in value &&
    value.status === "completed" &&
    "result" in value &&
    isMemberInvitation(value.result) &&
    isInvitationCreationSnapshot(value.result) &&
    value.result.targetId.toLowerCase() === value.orgId.toLowerCase()
  );
}

function isMeta(value: unknown): value is ApiMeta {
  return (
    isObject(value) &&
    "requestId" in value &&
    isUuid(value.requestId) &&
    "serverTime" in value &&
    isTimestamp(value.serverTime) &&
    "revision" in value &&
    nullable(value.revision, isPositiveInteger) &&
    "nextCursor" in value &&
    value.nextCursor === null &&
    "hasMore" in value &&
    value.hasMore === false &&
    "operationId" in value &&
    nullable(value.operationId, isUuid)
  );
}

export function isMemberInvitationApiResponse<T>(
  value: unknown,
  guard: (data: unknown) => data is T,
): value is ApiResponse<T> {
  return (
    isObject(value) &&
    onlyKeys(value, ["data", "meta"]) &&
    "data" in value &&
    guard(value.data) &&
    "meta" in value &&
    isMeta(value.meta)
  );
}

export function memberInvitationFailureMessage(status: number, code?: string): string {
  if (code === "IDEMPOTENCY_MISMATCH")
    return "原提交标识已用于其他邀请内容，请保留原标识并查询原操作。";
  if (code === "REVISION_CONFLICT") return "机构权限版本已有变化，请重新读取邀请上下文。";
  if (code === "STATE_TRANSITION_INVALID") return "邀请状态已有变化，请查询原操作及当前邀请。";
  if (status === 401) return "会话已失效，请重新登录后核对原操作。";
  if (status === 403) return "会话验证未通过或没有邀请管理权限，请核对当前账号与机构。";
  if (status === 404) return "没有当前账号可读取的邀请或操作，请核对原机构和标识。";
  if (status === 409) return "邀请内容或权限已有变化，请查询原操作后重新读取。";
  if (status === 410) return "邀请或验证已过期，请重新读取当前邀请。";
  if (status === 422 || status === 400) return "邀请内容不完整或不符合要求，请核对标出的字段。";
  if (status === 429) return "邀请请求较频繁，请稍后使用原提交标识重试。";
  return "邀请服务暂不可用，请稍后重新读取。";
}

function errorField(value: string): MemberInvitationErrorField {
  switch (value) {
    case "inviteeContact":
    case "name":
    case "role":
    case "resourceIds":
    case "actions":
    case "expiresAt":
    case "orgId":
    case "operationId":
    case "x-organization-id":
      return value;
    default:
      return "request";
  }
}

function isErrorCode(value: unknown): value is string {
  return (
    typeof value === "string" &&
    [
      "SESSION_EXPIRED",
      "GRANT_DENIED",
      "RESOURCE_NOT_FOUND",
      "REVISION_CONFLICT",
      "STATE_TRANSITION_INVALID",
      "IDEMPOTENCY_MISMATCH",
      "RESOURCE_EXPIRED",
      "VALIDATION_FAILED",
      "RATE_LIMITED",
      "SERVICE_UNAVAILABLE",
    ].includes(value)
  );
}

export function memberInvitationErrorDetails(
  value: unknown,
  status: number,
): MemberInvitationErrorDetails | null {
  if (!isObject(value) || !("error" in value) || !isObject(value.error)) return null;
  const error = value.error;
  if (
    !("code" in error) ||
    !isErrorCode(error.code) ||
    !("message" in error) ||
    typeof error.message !== "string" ||
    !("retryable" in error) ||
    typeof error.retryable !== "boolean" ||
    !("requestId" in error) ||
    !isUuid(error.requestId) ||
    !("currentRevision" in error) ||
    !nullable(error.currentRevision, isPositiveInteger) ||
    !("fieldErrors" in error) ||
    !Array.isArray(error.fieldErrors)
  )
    return null;
  const fields: MemberInvitationFieldError[] = [];
  for (const item of error.fieldErrors as unknown[]) {
    if (
      !isObject(item) ||
      !("field" in item) ||
      typeof item.field !== "string" ||
      !("code" in item) ||
      typeof item.code !== "string" ||
      !("message" in item) ||
      typeof item.message !== "string"
    )
      return null;
    fields.push({
      field: errorField(item.field),
      code: "INVALID_FIELD",
      message: "请检查此项输入。",
    });
  }
  return {
    code: error.code,
    message: memberInvitationFailureMessage(status, error.code),
    fieldErrors: fields,
    retryable: error.retryable,
    requestId: error.requestId,
    currentRevision: error.currentRevision,
  };
}
