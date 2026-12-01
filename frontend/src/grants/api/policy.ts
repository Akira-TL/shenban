import type { GrantPolicy, GrantRoleRule, GrantSubject } from "./contracts.ts";
import {
  isConsentPurpose,
  isGrantScope,
  isList,
  isObject,
  isOrigin,
  isPositiveInteger,
  isRole,
  isSubjectType,
  isText,
  isTimestamp,
  isUuid,
  nullable,
  onlyKeys,
  sameId,
  unique,
} from "./primitives.ts";

export function isGrantSubject(value: unknown): value is GrantSubject {
  if (
    !isObject(value) ||
    !onlyKeys(value, [
      "subjectType",
      "subjectId",
      "displayName",
      "orgId",
      "organizationName",
      "role",
      "membershipId",
      "membershipRevision",
    ]) ||
    !("subjectType" in value) ||
    !isSubjectType(value.subjectType) ||
    !("subjectId" in value) ||
    !isUuid(value.subjectId) ||
    !("displayName" in value) ||
    !isText(value.displayName) ||
    !("orgId" in value) ||
    !isUuid(value.orgId) ||
    !("organizationName" in value) ||
    !isText(value.organizationName) ||
    !("role" in value) ||
    !nullable(value.role, isRole) ||
    !("membershipId" in value) ||
    !nullable(value.membershipId, isUuid) ||
    !("membershipRevision" in value) ||
    !nullable(value.membershipRevision, isPositiveInteger)
  )
    return false;
  return value.subjectType === "organization"
    ? sameId(value.subjectId, value.orgId) &&
        value.role === null &&
        value.membershipId === null &&
        value.membershipRevision === null
    : value.role !== null && value.membershipId !== null && value.membershipRevision !== null;
}

function isRoleRule(value: unknown): value is GrantRoleRule {
  return (
    isObject(value) &&
    onlyKeys(value, ["role", "scopes"]) &&
    "role" in value &&
    isRole(value.role) &&
    "scopes" in value &&
    isList(value.scopes, isGrantScope) &&
    unique(value.scopes)
  );
}

export function isGrantPolicy(value: unknown): value is GrantPolicy {
  if (
    !isObject(value) ||
    !onlyKeys(value, [
      "available",
      "subject",
      "dataOrigin",
      "policyVersion",
      "provisional",
      "approvalRef",
      "approvedAt",
      "validUntil",
      "scopes",
      "purposes",
      "roles",
      "reason",
    ]) ||
    !("available" in value) ||
    typeof value.available !== "boolean" ||
    !("subject" in value) ||
    !isGrantSubject(value.subject) ||
    !("dataOrigin" in value) ||
    !isOrigin(value.dataOrigin) ||
    !("policyVersion" in value) ||
    !nullable(value.policyVersion, isText) ||
    (value.policyVersion !== null && value.policyVersion.length > 256) ||
    !("provisional" in value) ||
    typeof value.provisional !== "boolean" ||
    !("approvalRef" in value) ||
    !nullable(value.approvalRef, isText) ||
    (value.approvalRef !== null && value.approvalRef.length > 256) ||
    !("approvedAt" in value) ||
    !nullable(value.approvedAt, isTimestamp) ||
    !("validUntil" in value) ||
    !nullable(value.validUntil, isTimestamp) ||
    !("scopes" in value) ||
    !isList(value.scopes, isGrantScope) ||
    !unique(value.scopes) ||
    !("purposes" in value) ||
    !isList(value.purposes, isConsentPurpose) ||
    !unique(value.purposes) ||
    !("roles" in value) ||
    !isList(value.roles, isRoleRule) ||
    !unique(value.roles.map((rule) => rule.role)) ||
    !("reason" in value) ||
    !nullable(value.reason, isText)
  )
    return false;
  if (!value.available) return true;
  return (
    value.policyVersion !== null &&
    value.validUntil !== null &&
    value.scopes.length > 0 &&
    value.purposes.includes("service") &&
    (value.dataOrigin !== "real" ||
      (!value.provisional && value.approvalRef !== null && value.approvedAt !== null))
  );
}
