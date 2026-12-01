import {
  isInputText,
  isList,
  isObject,
  isPositiveInteger,
  isTimestamp,
  isUuid,
  normalizedText,
  onlyKeys,
} from "../member-invitations/primitives.ts";
import { isMemberCursor, isMemberIdentifier, isMemberRole } from "../members/guards.ts";
import type { PatchMember, ReadMemberOrganizationsOptions } from "./contracts.ts";
import { MemberMutationError } from "./http.ts";

export function identifier(value: string): string {
  if (!isMemberIdentifier(value))
    throw new MemberMutationError("请提供完整的机构、成员或操作标识。", { kind: "input" });
  return value.toLowerCase();
}

export function organizationHeaders(orgId: string): Headers {
  return new Headers({ "X-Organization-ID": orgId });
}

function isPatchMember(value: unknown): value is PatchMember {
  return (
    isObject(value) &&
    onlyKeys(value, [
      "expectedRevision",
      "role",
      "resourceIds",
      "actions",
      "expiresAt",
      "status",
    ]) &&
    "expectedRevision" in value &&
    isPositiveInteger(value.expectedRevision) &&
    Object.keys(value).some((key) => key !== "expectedRevision") &&
    (!("role" in value) || isMemberRole(value.role)) &&
    (!("resourceIds" in value) || isList(value.resourceIds, isUuid)) &&
    (!("actions" in value) ||
      isList(value.actions, (action): action is string => {
        return isInputText(action) && !normalizedText(action).includes("*");
      })) &&
    (!("expiresAt" in value) || isTimestamp(value.expiresAt)) &&
    (!("status" in value) || value.status === "active" || value.status === "suspended")
  );
}

export function patchBody(value: PatchMember): PatchMember {
  if (!isPatchMember(value))
    throw new MemberMutationError("请提供当前版本及至少一项有效的成员权限或状态修改。", {
      kind: "input",
    });
  return {
    expectedRevision: value.expectedRevision,
    ...(value.role === undefined ? {} : { role: value.role }),
    ...(value.resourceIds === undefined
      ? {}
      : { resourceIds: [...new Set(value.resourceIds.map((id) => id.toLowerCase()))].sort() }),
    ...(value.actions === undefined
      ? {}
      : { actions: [...new Set(value.actions.map(normalizedText))].sort() }),
    ...(value.expiresAt === undefined ? {} : { expiresAt: value.expiresAt }),
    ...(value.status === undefined ? {} : { status: value.status }),
  };
}

export function writeHeaders(orgId: string, csrf: string, key: string): Headers {
  if (
    !isUuid(key) ||
    typeof csrf !== "string" ||
    csrf !== csrf.trim() ||
    !/^[\x21-\x7e]{1,4096}$/.test(csrf)
  )
    throw new MemberMutationError("请提供稳定的原提交标识和实际会话验证信息。", {
      kind: "input",
    });
  const headers = organizationHeaders(orgId);
  headers.set("Content-Type", "application/json");
  headers.set("X-CSRF-Token", csrf);
  headers.set("Idempotency-Key", key);
  return headers;
}

export function organizationQuery(options: ReadMemberOrganizationsOptions): URLSearchParams {
  const limit = options.limit ?? 20;
  if (
    !Number.isSafeInteger(limit) ||
    limit < 1 ||
    limit > 100 ||
    (options.cursor !== undefined && !isMemberCursor(options.cursor))
  )
    throw new MemberMutationError("请提供有效的机构分页条数和原查询位置。", { kind: "input" });
  const query = new URLSearchParams({ limit: String(limit) });
  if (options.cursor !== undefined) query.set("cursor", options.cursor);
  return query;
}
