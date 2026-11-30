import type {
  Member,
  MemberCursor,
  MemberErrorDetails,
  MemberFieldError,
  MemberPageMeta,
  MemberPageOptions,
  MemberPageResponse,
  MemberRole,
  MemberStatus,
} from "./contracts.ts";

function isObject(value: unknown): value is object {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isText(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

export function isMemberIdentifier(value: unknown): value is string {
  return (
    typeof value === "string" &&
    /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value)
  );
}

export function isMemberRole(value: unknown): value is MemberRole {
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

export function isMemberStatus(value: unknown): value is MemberStatus {
  return value === "invited" || value === "active" || value === "suspended" || value === "expired";
}

export function isMemberCursor(value: unknown): value is MemberCursor {
  return isText(value) && value.length <= 2048;
}

function isTimestamp(value: unknown): value is string {
  return (
    typeof value === "string" &&
    /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/.test(value) &&
    Number.isFinite(Date.parse(value))
  );
}

function isRevision(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

function isStringArray(value: unknown): value is readonly string[] {
  return Array.isArray(value) && value.every((item: unknown) => isText(item));
}

export function memberRequestId(value: unknown): string | null {
  return typeof value === "string" && /^[\w.:-]{1,120}$/.test(value) ? value : null;
}

export function memberResponseRequestId(value: unknown): string | null {
  if (!isObject(value) || !("meta" in value) || !isObject(value.meta)) return null;
  return "requestId" in value.meta ? memberRequestId(value.meta.requestId) : null;
}

export function isMember(value: unknown): value is Member {
  return (
    isObject(value) &&
    "membershipId" in value &&
    isMemberIdentifier(value.membershipId) &&
    "userId" in value &&
    isMemberIdentifier(value.userId) &&
    "orgId" in value &&
    isMemberIdentifier(value.orgId) &&
    "role" in value &&
    isMemberRole(value.role) &&
    "resources" in value &&
    isStringArray(value.resources) &&
    "actions" in value &&
    isStringArray(value.actions) &&
    "status" in value &&
    isMemberStatus(value.status) &&
    "expiresAt" in value &&
    isTimestamp(value.expiresAt) &&
    "revision" in value &&
    isRevision(value.revision) &&
    value.revision >= 1 &&
    "displayName" in value &&
    isText(value.displayName) &&
    [...value.displayName].length <= 30 &&
    "createdAt" in value &&
    isTimestamp(value.createdAt) &&
    "updatedAt" in value &&
    isTimestamp(value.updatedAt) &&
    "createdBy" in value &&
    isMemberIdentifier(value.createdBy)
  );
}

function isPageMeta(value: unknown): value is MemberPageMeta {
  return (
    isObject(value) &&
    "requestId" in value &&
    memberRequestId(value.requestId) !== null &&
    "serverTime" in value &&
    isTimestamp(value.serverTime) &&
    (!("revision" in value) || value.revision === null || isRevision(value.revision)) &&
    (!("operationId" in value) || value.operationId === null || isText(value.operationId)) &&
    "hasMore" in value &&
    "nextCursor" in value &&
    ((value.hasMore === true && isMemberCursor(value.nextCursor)) ||
      (value.hasMore === false && value.nextCursor === null))
  );
}

export function isMemberPageResponse(value: unknown): value is MemberPageResponse {
  return (
    isObject(value) &&
    "data" in value &&
    Array.isArray(value.data) &&
    value.data.every((item: unknown) => isMember(item)) &&
    "meta" in value &&
    isPageMeta(value.meta)
  );
}

function creationOrder(first: Member, second: Member): number {
  const milliseconds = Date.parse(first.createdAt) - Date.parse(second.createdAt);
  if (milliseconds !== 0) return milliseconds;
  const firstFraction = /\.(\d+)/.exec(first.createdAt)?.[1]?.slice(3) ?? "";
  const secondFraction = /\.(\d+)/.exec(second.createdAt)?.[1]?.slice(3) ?? "";
  const length = Math.max(firstFraction.length, secondFraction.length);
  const left = firstFraction.padEnd(length, "0");
  const right = secondFraction.padEnd(length, "0");
  if (left !== right) return left > right ? 1 : -1;
  const firstId = first.membershipId.toLowerCase();
  const secondId = second.membershipId.toLowerCase();
  return firstId === secondId ? 0 : firstId > secondId ? 1 : -1;
}

export function matchesMemberPage(reply: MemberPageResponse, options: MemberPageOptions): boolean {
  const limit = options.limit ?? 20;
  if (reply.data.length > limit) return false;
  if (
    reply.meta.hasMore &&
    (reply.data.length !== limit || reply.meta.nextCursor === options.cursor)
  )
    return false;
  const ids = new Set<string>();
  for (const [index, member] of reply.data.entries()) {
    const id = member.membershipId.toLowerCase();
    if (
      member.orgId.toLowerCase() !== options.orgId.toLowerCase() ||
      (options.role !== undefined && member.role !== options.role) ||
      (options.status !== undefined && member.status !== options.status) ||
      ids.has(id)
    )
      return false;
    const previous = reply.data[index - 1];
    if (previous !== undefined && creationOrder(previous, member) <= 0) return false;
    ids.add(id);
  }
  return true;
}

export function memberFieldMessage(field: string): string {
  switch (field.split(".").at(-1)) {
    case "orgId":
    case "X-Organization-ID":
    case "x-organization-id":
      return "请从当前账号的机构成员资格中选择有效机构。";
    case "q":
      return "搜索内容最多100字。";
    case "role":
      return "请选择有效的工作人员角色。";
    case "status":
      return "请选择有效的成员状态。";
    case "limit":
      return "每页条数须为1至100的整数。";
    case "cursor":
      return "分页游标无效，请从第一页重新读取。";
    default:
      return "请求字段无效，请核对后重新读取。";
  }
}

function isFieldError(value: unknown): value is MemberFieldError {
  return (
    isObject(value) &&
    "field" in value &&
    isText(value.field) &&
    /^[\w.:[\]-]{1,160}$/.test(value.field) &&
    "code" in value &&
    isText(value.code) &&
    /^[\w.:-]{1,120}$/.test(value.code) &&
    "message" in value &&
    isText(value.message)
  );
}

export function memberErrorDetails(value: unknown): MemberErrorDetails | null {
  if (!isObject(value) || !("error" in value) || !isObject(value.error)) return null;
  const error = value.error;
  if (
    !("code" in error) ||
    typeof error.code !== "string" ||
    !/^[\w.:-]{1,120}$/.test(error.code) ||
    !("message" in error) ||
    !isText(error.message) ||
    !("fieldErrors" in error) ||
    !Array.isArray(error.fieldErrors) ||
    !error.fieldErrors.every((item: unknown) => isFieldError(item)) ||
    !("retryable" in error) ||
    typeof error.retryable !== "boolean" ||
    !("requestId" in error) ||
    memberRequestId(error.requestId) === null ||
    typeof error.requestId !== "string"
  )
    return null;
  const currentRevision = "currentRevision" in error ? error.currentRevision : null;
  if (currentRevision !== null && !isRevision(currentRevision)) return null;
  return {
    code: error.code,
    requestId: error.requestId,
    retryable: error.retryable,
    fieldErrors: error.fieldErrors.map((field: MemberFieldError) => ({
      field: field.field,
      code: field.code,
      message: memberFieldMessage(field.field),
    })),
    currentRevision,
  };
}
