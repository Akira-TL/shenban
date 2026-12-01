import type {
  CreatedFamilyInvitation,
  CreateFamilyInvitationBody,
  FamilyInvitation,
  FamilyInvitationContext,
  FamilyInvitationOperation,
  FamilyInvitationRule,
  InvitationStatus,
} from "./contracts.ts";
import {
  isList,
  isObject,
  isOrigin,
  isPositiveInteger,
  isTimestamp,
  isUuid,
  noLaterThan,
  nullable,
  onlyKeys,
  sameId,
  unique,
  uniqueIds,
} from "../api/primitives.ts";

function hasFields<const Keys extends readonly string[]>(
  value: unknown,
  keys: Keys,
  exact = true,
): value is { readonly [Key in Keys[number]]: unknown } {
  if (!isObject(value)) return false;
  return keys.every((key) => key in value) && (!exact || onlyKeys(value, keys));
}

export function text(value: unknown, maximum = 256): value is string {
  return (
    typeof value === "string" &&
    value.length > 0 &&
    [...value].length <= maximum &&
    value === value.trim() &&
    value === value.normalize("NFC") &&
    !/\p{C}/u.test(value)
  );
}

export function digest(value: unknown): value is string {
  return typeof value === "string" && /^[0-9a-f]{64}$/.test(value);
}

export function timezone(value: unknown): value is string {
  if (!text(value)) return false;
  try {
    new Intl.DateTimeFormat("zh-CN", { timeZone: value }).format(0);
    return true;
  } catch {
    return false;
  }
}

export function status(value: unknown): value is InvitationStatus {
  return value === "invited" || value === "accepted" || value === "expired" || value === "revoked";
}

function actions(value: unknown): value is readonly string[] {
  return (
    isList(value, (item): item is string => text(item)) &&
    unique(value) &&
    value.every((item) => !item.includes("*") && item !== "audio.read")
  );
}

function rule(value: unknown): value is FamilyInvitationRule {
  return (
    hasFields(value, ["role", "actions", "maximumDurationSeconds"]) &&
    value.role === "co_guardian" &&
    actions(value.actions) &&
    isPositiveInteger(value.maximumDurationSeconds)
  );
}

export function isFamilyInvitationContext(value: unknown): value is FamilyInvitationContext {
  if (!(
    hasFields(value, [
      "childId",
      "familyId",
      "guardianId",
      "relationshipId",
      "relationshipRevision",
      "timezone",
      "dataOrigin",
      "available",
      "policyVersion",
      "policyDigest",
      "validUntil",
      "provisional",
      "rules",
      "reason",
    ]) &&
    isUuid(value.childId) &&
    isUuid(value.familyId) &&
    isUuid(value.guardianId) &&
    isUuid(value.relationshipId) &&
    isPositiveInteger(value.relationshipRevision) &&
    nullable(value.timezone, timezone) &&
    isOrigin(value.dataOrigin) &&
    typeof value.available === "boolean" &&
    nullable(value.policyVersion, text) &&
    nullable(value.policyDigest, digest) &&
    nullable(value.validUntil, isTimestamp) &&
    (value.provisional === null || typeof value.provisional === "boolean") &&
    isList(value.rules, rule) &&
    unique(value.rules.map((item) => item.role)) &&
    nullable(value.reason, text)
  ))
    return false;
  return (
    !value.available ||
    (value.timezone !== null &&
      value.policyVersion !== null &&
      value.policyDigest !== null &&
      value.validUntil !== null &&
      value.provisional !== null &&
      value.rules.length > 0 &&
      (value.dataOrigin !== "real" || value.provisional === false))
  );
}

const invitationKeys = [
  "invitationId",
  "childId",
  "familyId",
  "inviterId",
  "name",
  "role",
  "scopes",
  "expiresAt",
  "status",
  "effectiveStatus",
  "revision",
  "policyVersion",
  "policyDigest",
  "acceptedBy",
  "relationshipId",
  "createdAt",
  "updatedAt",
  "createdBy",
  "dataOrigin",
] as const;

function invitationFields(value: unknown): value is FamilyInvitation {
  if (!(
    hasFields(value, invitationKeys, false) &&
    isUuid(value.invitationId) &&
    isUuid(value.childId) &&
    isUuid(value.familyId) &&
    isUuid(value.inviterId) &&
    text(value.name, 30) &&
    value.role === "co_guardian" &&
    actions(value.scopes) &&
    isTimestamp(value.expiresAt) &&
    status(value.status) &&
    (status(value.effectiveStatus) || value.effectiveStatus === "blocked") &&
    isPositiveInteger(value.revision) &&
    text(value.policyVersion) &&
    digest(value.policyDigest) &&
    nullable(value.acceptedBy, isUuid) &&
    nullable(value.relationshipId, isUuid) &&
    isTimestamp(value.createdAt) &&
    isTimestamp(value.updatedAt) &&
    isUuid(value.createdBy) &&
    sameId(value.createdBy, value.inviterId) &&
    isOrigin(value.dataOrigin) &&
    noLaterThan(value.createdAt, value.updatedAt) &&
    !noLaterThan(value.expiresAt, value.createdAt)
  ))
    return false;
  return (
    (value.status === "accepted"
      ? value.acceptedBy !== null && value.relationshipId !== null
      : value.acceptedBy === null && value.relationshipId === null) &&
    (value.status === "invited"
      ? value.effectiveStatus === "invited" || value.effectiveStatus === "blocked"
      : value.effectiveStatus === value.status)
  );
}

export function isFamilyInvitation(value: unknown): value is FamilyInvitation {
  return isObject(value) && onlyKeys(value, invitationKeys) && invitationFields(value);
}

function acceptancePath(value: unknown, invitationId: string): value is string | null {
  if (value === null) return true;
  if (typeof value !== "string" || !value.startsWith("/invitations/accept#")) return false;
  try {
    const url = new URL(value, "https://family.invalid");
    const fragment = new URLSearchParams(url.hash.slice(1));
    const token = fragment.get("token");
    return (
      url.origin === "https://family.invalid" &&
      url.pathname === "/invitations/accept" &&
      !url.search &&
      value === url.pathname + url.hash &&
      [...fragment.keys()].length === 2 &&
      fragment.getAll("invitationId").length === 1 &&
      fragment.getAll("token").length === 1 &&
      isUuid(fragment.get("invitationId")) &&
      sameId(fragment.get("invitationId") ?? "", invitationId) &&
      typeof token === "string" &&
      /^[A-Za-z0-9_-]{32,128}$/.test(token)
    );
  } catch {
    return false;
  }
}

export function isCreatedFamilyInvitation(value: unknown): value is CreatedFamilyInvitation {
  return (
    isObject(value) &&
    onlyKeys(value, [...invitationKeys, "acceptancePath", "deliveryStatus"]) &&
    invitationFields(value) &&
    "acceptancePath" in value &&
    acceptancePath(value.acceptancePath, value.invitationId) &&
    "deliveryStatus" in value &&
    value.deliveryStatus === "not_sent" &&
    (value.acceptancePath === null ||
      (value.status === "invited" && value.effectiveStatus === "invited"))
  );
}

export function isFamilyInvitations(value: unknown): value is readonly FamilyInvitation[] {
  return (
    isList(value, isFamilyInvitation) &&
    value.length <= 100 &&
    uniqueIds(value.map((item) => item.invitationId))
  );
}

export function isFamilyInvitationOperation(value: unknown): value is FamilyInvitationOperation {
  return (
    hasFields(value, ["operationId", "childId", "status", "result"]) &&
    isUuid(value.operationId) &&
    isUuid(value.childId) &&
    value.status === "completed" &&
    isFamilyInvitation(value.result) &&
    sameId(value.result.childId, value.childId)
  );
}

export function isCreateBody(value: unknown): value is CreateFamilyInvitationBody {
  return (
    hasFields(value, [
      "childId",
      "inviteeContact",
      "name",
      "role",
      "expiresAt",
      "policyVersion",
      "policyDigest",
    ]) &&
    isUuid(value.childId) &&
    text(value.inviteeContact) &&
    text(value.name, 30) &&
    value.role === "co_guardian" &&
    isTimestamp(value.expiresAt) &&
    text(value.policyVersion) &&
    digest(value.policyDigest)
  );
}
