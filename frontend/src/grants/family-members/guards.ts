import type { FamilyMember } from "./contracts.ts";
import {
  isList,
  isObject,
  isOrigin,
  isPositiveInteger,
  isTimestamp,
  isUuid,
  noLaterThan,
  onlyKeys,
  uniqueIds,
} from "../api/primitives.ts";

function name(value: unknown): value is string {
  return (
    typeof value === "string" &&
    value === value.trim() &&
    value.normalize("NFC") === value &&
    [...value].length >= 1 &&
    [...value].length <= 30
  );
}

export function isFamilyMember(value: unknown): value is FamilyMember {
  return (
    isObject(value) &&
    onlyKeys(value, [
      "relationshipId",
      "childId",
      "guardianId",
      "displayName",
      "accountStatus",
      "role",
      "relationshipStatus",
      "verifiedAt",
      "archivedAt",
      "revision",
      "createdAt",
      "updatedAt",
      "createdBy",
      "dataOrigin",
    ]) &&
    "relationshipId" in value &&
    isUuid(value.relationshipId) &&
    "childId" in value &&
    isUuid(value.childId) &&
    "guardianId" in value &&
    isUuid(value.guardianId) &&
    "displayName" in value &&
    name(value.displayName) &&
    "accountStatus" in value &&
    (value.accountStatus === "active" || value.accountStatus === "suspended") &&
    "role" in value &&
    (value.role === "primary" || value.role === "co_guardian") &&
    "relationshipStatus" in value &&
    (value.relationshipStatus === "pending" ||
      value.relationshipStatus === "verified" ||
      value.relationshipStatus === "revoked") &&
    "verifiedAt" in value &&
    (value.verifiedAt === null || isTimestamp(value.verifiedAt)) &&
    "archivedAt" in value &&
    (value.archivedAt === null || isTimestamp(value.archivedAt)) &&
    "revision" in value &&
    isPositiveInteger(value.revision) &&
    "createdAt" in value &&
    isTimestamp(value.createdAt) &&
    "updatedAt" in value &&
    isTimestamp(value.updatedAt) &&
    noLaterThan(value.createdAt, value.updatedAt) &&
    (value.verifiedAt === null || noLaterThan(value.verifiedAt, value.updatedAt)) &&
    (value.archivedAt === null ||
      (noLaterThan(value.createdAt, value.archivedAt) &&
        noLaterThan(value.archivedAt, value.updatedAt))) &&
    "createdBy" in value &&
    isUuid(value.createdBy) &&
    "dataOrigin" in value &&
    isOrigin(value.dataOrigin)
  );
}

export function isFamilyMembers(value: unknown): value is readonly FamilyMember[] {
  return (
    isList(value, isFamilyMember) &&
    value.length <= 100 &&
    uniqueIds(value.map((item) => item.relationshipId)) &&
    uniqueIds(value.map((item) => item.guardianId))
  );
}
