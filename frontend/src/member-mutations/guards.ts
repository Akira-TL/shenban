import type { ApiMeta } from "../member-invitations/contracts.ts";
import {
  isList,
  isObject,
  isOrigin,
  isPositiveInteger,
  isText,
  isTimestamp,
  isUuid,
  noLaterThan,
  onlyKeys,
  unique,
} from "../member-invitations/primitives.ts";
import { isMember, isMemberCursor, isMemberRole } from "../members/guards.ts";
import type {
  Member,
  MemberMutationMeta,
  MemberMutationOperation,
  MemberOrganizationsMeta,
  MemberReadMeta,
  MemberSummary,
  MemberSummaryMeta,
  OrganizationChoice,
  RoleCount,
} from "./contracts.ts";

function isCount(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

function isAction(value: unknown): value is string {
  return isText(value) && !value.includes("*");
}

const memberKeys = [
  "membershipId",
  "userId",
  "orgId",
  "role",
  "resources",
  "actions",
  "status",
  "expiresAt",
  "revision",
  "displayName",
  "createdAt",
  "updatedAt",
  "createdBy",
];

export function isMemberView(value: unknown): value is Member {
  return (
    isMember(value) &&
    onlyKeys(value, memberKeys) &&
    isList(value.resources, isUuid) &&
    unique(value.resources.map((id) => id.toLowerCase())) &&
    isList(value.actions, isAction) &&
    unique(value.actions) &&
    isTimestamp(value.expiresAt) &&
    isTimestamp(value.createdAt) &&
    isTimestamp(value.updatedAt) &&
    noLaterThan(value.createdAt, value.updatedAt)
  );
}

export function isOrganizationChoice(value: unknown): value is OrganizationChoice {
  return (
    isObject(value) &&
    onlyKeys(value, [
      "orgId",
      "name",
      "dataOrigin",
      "membershipId",
      "membershipRevision",
      "expiresAt",
    ]) &&
    "orgId" in value &&
    isUuid(value.orgId) &&
    "name" in value &&
    isText(value.name) &&
    "dataOrigin" in value &&
    isOrigin(value.dataOrigin) &&
    "membershipId" in value &&
    isUuid(value.membershipId) &&
    "membershipRevision" in value &&
    isPositiveInteger(value.membershipRevision) &&
    "expiresAt" in value &&
    isTimestamp(value.expiresAt)
  );
}

export function isOrganizationChoices(value: unknown): value is readonly OrganizationChoice[] {
  return (
    isList(value, isOrganizationChoice) &&
    unique(value.map((choice) => choice.orgId.toLowerCase())) &&
    unique(value.map((choice) => choice.membershipId.toLowerCase()))
  );
}

function isRoleCount(value: unknown): value is RoleCount {
  return (
    isObject(value) &&
    onlyKeys(value, ["role", "count"]) &&
    "role" in value &&
    isMemberRole(value.role) &&
    "count" in value &&
    isCount(value.count)
  );
}

export function isMemberSummary(value: unknown): value is MemberSummary {
  return (
    isObject(value) &&
    onlyKeys(value, [
      "orgId",
      "totalMemberCount",
      "effectiveMemberCount",
      "pendingInvitationCount",
      "roleCounts",
    ]) &&
    "orgId" in value &&
    isUuid(value.orgId) &&
    "totalMemberCount" in value &&
    isCount(value.totalMemberCount) &&
    "effectiveMemberCount" in value &&
    isCount(value.effectiveMemberCount) &&
    value.effectiveMemberCount <= value.totalMemberCount &&
    "pendingInvitationCount" in value &&
    isCount(value.pendingInvitationCount) &&
    "roleCounts" in value &&
    isList(value.roleCounts, isRoleCount) &&
    value.roleCounts.length === 9 &&
    unique(value.roleCounts.map((count) => count.role)) &&
    value.roleCounts.reduce((sum, count) => sum + count.count, 0) === value.effectiveMemberCount
  );
}

export function isMemberMutationOperation(value: unknown): value is MemberMutationOperation {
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
    isMemberView(value.result) &&
    value.orgId.toLowerCase() === value.result.orgId.toLowerCase()
  );
}

function isMetadata(value: unknown): value is ApiMeta {
  return (
    isObject(value) &&
    onlyKeys(value, [
      "requestId",
      "serverTime",
      "revision",
      "operationId",
      "nextCursor",
      "hasMore",
    ]) &&
    "requestId" in value &&
    isUuid(value.requestId) &&
    "serverTime" in value &&
    isTimestamp(value.serverTime) &&
    "revision" in value &&
    (value.revision === null || isPositiveInteger(value.revision)) &&
    "operationId" in value &&
    (value.operationId === null || isUuid(value.operationId)) &&
    "hasMore" in value &&
    "nextCursor" in value &&
    ((value.hasMore === true && isMemberCursor(value.nextCursor)) ||
      (value.hasMore === false && value.nextCursor === null))
  );
}

export function isMemberReadMeta(value: unknown): value is MemberReadMeta {
  return (
    isMetadata(value) &&
    isPositiveInteger(value.revision) &&
    value.operationId === null &&
    value.hasMore === false &&
    value.nextCursor === null
  );
}

export function isMemberMutationMeta(value: unknown): value is MemberMutationMeta {
  return (
    isMetadata(value) &&
    isPositiveInteger(value.revision) &&
    isUuid(value.operationId) &&
    value.hasMore === false &&
    value.nextCursor === null
  );
}

export function isMemberOrganizationsMeta(value: unknown): value is MemberOrganizationsMeta {
  return isMetadata(value) && value.revision === null && value.operationId === null;
}

export function isMemberSummaryMeta(value: unknown): value is MemberSummaryMeta {
  return isMemberOrganizationsMeta(value) && value.hasMore === false && value.nextCursor === null;
}
