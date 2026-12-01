import type { GrantManagementContext, GrantManagementContextReply } from "./contracts.ts";
import { invalidGrantReply, invalidInput } from "./errors.ts";
import { readRequest } from "./http.ts";
import { isEmptyGrantMeta } from "./metadata.ts";
import { isObject, isOrigin, isPositiveInteger, isUuid, onlyKeys, sameId } from "./primitives.ts";

function isTimezone(value: unknown): value is string {
  if (typeof value !== "string" || !/^[A-Za-z][A-Za-z0-9_+-]*(?:\/[A-Za-z0-9_+.-]+)*$/.test(value))
    return false;
  try {
    new Intl.DateTimeFormat("zh-CN", { timeZone: value });
    return true;
  } catch {
    return false;
  }
}

function isManagementContext(value: unknown): value is GrantManagementContext {
  return (
    isObject(value) &&
    onlyKeys(value, [
      "childId",
      "guardianId",
      "relationshipId",
      "relationshipRevision",
      "relationshipRole",
      "relationshipVerified",
      "timezone",
      "dataOrigin",
    ]) &&
    "childId" in value &&
    isUuid(value.childId) &&
    "guardianId" in value &&
    isUuid(value.guardianId) &&
    "relationshipId" in value &&
    isUuid(value.relationshipId) &&
    "relationshipRevision" in value &&
    isPositiveInteger(value.relationshipRevision) &&
    "relationshipRole" in value &&
    value.relationshipRole === "primary" &&
    "relationshipVerified" in value &&
    value.relationshipVerified === true &&
    "timezone" in value &&
    isTimezone(value.timezone) &&
    "dataOrigin" in value &&
    isOrigin(value.dataOrigin)
  );
}

export async function readGrantManagementContext(
  childId: string,
  guardianId: string,
  signal?: AbortSignal,
): Promise<GrantManagementContextReply> {
  if (
    !isUuid(childId) ||
    !isUuid(guardianId) ||
    (signal !== undefined && !(signal instanceof AbortSignal))
  )
    throw invalidInput("请提供当前儿童和账号的真实标识。");
  const selectedChild = childId.toLowerCase();
  const selectedGuardian = guardianId.toLowerCase();
  const reply = await readRequest(
    `/children/${selectedChild}/grant-management-context`,
    isManagementContext,
    isEmptyGrantMeta,
    signal,
  );
  if (
    !sameId(reply.data.childId, selectedChild) ||
    !sameId(reply.data.guardianId, selectedGuardian)
  )
    throw invalidGrantReply(reply.meta.requestId);
  return reply;
}
