import type { ApiMeta } from "../../member-invitations/contracts.ts";
import {
  isList,
  isObject,
  isPositiveInteger,
  isText,
  isTimestamp,
  isUuid,
  nullable,
  onlyKeys,
  sameInstant,
  sameSet,
  unique,
} from "../../member-invitations/primitives.ts";
import { isMemberRole, isMemberStatus } from "../../members/guards.ts";
import type { AuditDetail, AuditView, MemberPermissions, PermissionChange } from "./contracts.ts";

export function isAuditView(value: unknown): value is AuditView {
  if (!isObject(value) || !("diff" in value) || !isObject(value.diff)) return false;
  const diff = value.diff;
  return (
    onlyKeys(value, [
      "auditId",
      "actorId",
      "orgId",
      "childId",
      "resourceType",
      "resourceId",
      "action",
      "diff",
      "purpose",
      "requestId",
      "serverTime",
      "result",
    ]) &&
    "auditId" in value &&
    isUuid(value.auditId) &&
    "actorId" in value &&
    isUuid(value.actorId) &&
    "orgId" in value &&
    nullable(value.orgId, isUuid) &&
    "childId" in value &&
    nullable(value.childId, isUuid) &&
    "resourceType" in value &&
    isText(value.resourceType) &&
    "resourceId" in value &&
    isUuid(value.resourceId) &&
    "action" in value &&
    isText(value.action) &&
    "purpose" in value &&
    nullable(value.purpose, isText) &&
    "requestId" in value &&
    isText(value.requestId) &&
    "serverTime" in value &&
    isTimestamp(value.serverTime) &&
    "result" in value &&
    isText(value.result) &&
    onlyKeys(diff, ["fields", "revision"]) &&
    "fields" in diff &&
    isList(diff.fields, isText) &&
    unique(diff.fields) &&
    "revision" in diff &&
    isPositiveInteger(diff.revision)
  );
}

export function isAuditViews(value: unknown): value is readonly AuditView[] {
  return isList(value, isAuditView) && unique(value.map((event) => event.auditId.toLowerCase()));
}

function isAction(value: unknown): value is string {
  return isText(value) && !value.includes("*");
}

function isMemberPermissions(value: unknown): value is MemberPermissions {
  return (
    isObject(value) &&
    onlyKeys(value, ["role", "resourceIds", "actions", "expiresAt", "status", "revision"]) &&
    "role" in value &&
    isMemberRole(value.role) &&
    "resourceIds" in value &&
    isList(value.resourceIds, isUuid) &&
    unique(value.resourceIds.map((id) => id.toLowerCase())) &&
    "actions" in value &&
    isList(value.actions, isAction) &&
    unique(value.actions) &&
    "expiresAt" in value &&
    isTimestamp(value.expiresAt) &&
    "status" in value &&
    isMemberStatus(value.status) &&
    "revision" in value &&
    isPositiveInteger(value.revision)
  );
}

function isPermissionChange(value: unknown): value is PermissionChange {
  return (
    isObject(value) &&
    onlyKeys(value, [
      "operationId",
      "membershipId",
      "before",
      "after",
      "policyVersion",
      "suspensionEventId",
    ]) &&
    "operationId" in value &&
    isUuid(value.operationId) &&
    "membershipId" in value &&
    isUuid(value.membershipId) &&
    "before" in value &&
    isMemberPermissions(value.before) &&
    "after" in value &&
    isMemberPermissions(value.after) &&
    "policyVersion" in value &&
    nullable(value.policyVersion, isText) &&
    (!("suspensionEventId" in value) ||
      (isUuid(value.suspensionEventId) &&
        value.before.status !== "suspended" &&
        value.after.status === "suspended"))
  );
}

export function changedPermissionFields(change: PermissionChange): readonly string[] {
  const { before, after } = change;
  return [
    ...(before.role !== after.role ? ["role"] : []),
    ...(!sameSet(before.resourceIds, after.resourceIds) ? ["resources"] : []),
    ...(!sameSet(before.actions, after.actions) ? ["actions"] : []),
    ...(!sameInstant(before.expiresAt, after.expiresAt) ? ["expiresAt"] : []),
    ...(before.status !== after.status ? ["status"] : []),
  ];
}

export function isAuditDetail(value: unknown): value is AuditDetail {
  if (
    !isObject(value) ||
    !onlyKeys(value, ["event", "permissionChange"]) ||
    !("event" in value) ||
    !isAuditView(value.event) ||
    !("permissionChange" in value) ||
    !nullable(value.permissionChange, isPermissionChange)
  )
    return false;
  const { event, permissionChange: change } = value;
  if (change === null) return event.action !== "membership.updated";
  const fields = changedPermissionFields(change);
  return (
    event.action === "membership.updated" &&
    event.resourceType === "membership" &&
    event.childId === null &&
    event.purpose === null &&
    event.result === "success" &&
    change.membershipId === event.resourceId &&
    change.after.revision === change.before.revision + 1 &&
    change.after.revision === event.diff.revision &&
    fields.length > 0 &&
    sameSet(fields, event.diff.fields)
  );
}

export function isAuditMeta(value: unknown): value is ApiMeta {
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
    value.revision === null &&
    "operationId" in value &&
    value.operationId === null &&
    "nextCursor" in value &&
    "hasMore" in value &&
    ((value.hasMore === true && isText(value.nextCursor) && value.nextCursor.length <= 2048) ||
      (value.hasMore === false && value.nextCursor === null))
  );
}

export function isAuditDetailMeta(value: unknown): value is ApiMeta {
  return isAuditMeta(value) && value.hasMore === false && value.nextCursor === null;
}

export function sameAuditEvent(left: AuditView, right: AuditView): boolean {
  return (
    left.auditId === right.auditId &&
    left.actorId === right.actorId &&
    left.orgId === right.orgId &&
    left.childId === right.childId &&
    left.resourceType === right.resourceType &&
    left.resourceId === right.resourceId &&
    left.action === right.action &&
    left.purpose === right.purpose &&
    left.requestId === right.requestId &&
    left.result === right.result &&
    sameInstant(left.serverTime, right.serverTime) &&
    left.diff.revision === right.diff.revision &&
    sameSet(left.diff.fields, right.diff.fields)
  );
}
