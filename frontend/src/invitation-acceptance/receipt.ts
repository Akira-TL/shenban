import type { InvitationAccepted } from "../member-invitations/contracts.ts";
import { isInvitationAccepted } from "../member-invitations/lifecycle-guards.ts";
import { digest } from "../grants/family-invitations/guards.ts";
import {
  isList,
  isObject,
  isOrigin,
  isPositiveInteger,
  isText,
  isTimestamp,
  isUuid,
  onlyKeys,
  sameInstant,
  unique,
} from "../member-invitations/primitives.ts";
import { sameId } from "../grants/api/primitives.ts";

export interface FamilyInvitationAccepted extends Omit<
  InvitationAccepted,
  "membershipId" | "targetType"
> {
  readonly targetType: "family";
  readonly childId: string;
  readonly familyId: string;
  readonly relationshipId: string;
  readonly relationshipRevision: 1;
  readonly policyVersion: string;
  readonly policyDigest: string;
  readonly scopes: readonly string[];
  readonly createdAt: string;
  readonly updatedAt: string;
  readonly createdBy: string;
}

export type AcceptanceReceipt = FamilyInvitationAccepted | InvitationAccepted;

const familyFields = [
  "invitationId",
  "targetType",
  "targetId",
  "childId",
  "familyId",
  "relationshipId",
  "acceptedBy",
  "status",
  "acceptedAt",
  "invitationRevision",
  "relationshipRevision",
  "operationId",
  "policyVersion",
  "policyDigest",
  "scopes",
  "createdAt",
  "updatedAt",
  "createdBy",
  "dataOrigin",
] as const satisfies readonly (keyof FamilyInvitationAccepted)[];

function isFamilyReceipt(value: unknown): value is FamilyInvitationAccepted {
  if (!isObject(value) || !onlyKeys(value, familyFields)) return false;
  const receipt: Partial<Record<keyof FamilyInvitationAccepted, unknown>> = value;
  return (
    receipt.targetType === "family" &&
    receipt.status === "accepted" &&
    isUuid(receipt.invitationId) &&
    isUuid(receipt.operationId) &&
    isUuid(receipt.targetId) &&
    isUuid(receipt.familyId) &&
    sameId(receipt.targetId, receipt.familyId) &&
    isUuid(receipt.childId) &&
    isUuid(receipt.relationshipId) &&
    isUuid(receipt.acceptedBy) &&
    isUuid(receipt.createdBy) &&
    sameId(receipt.acceptedBy, receipt.createdBy) &&
    receipt.relationshipRevision === 1 &&
    isPositiveInteger(receipt.invitationRevision) &&
    receipt.invitationRevision >= 2 &&
    typeof receipt.policyVersion === "string" &&
    receipt.policyVersion.length > 0 &&
    [...receipt.policyVersion].length <= 256 &&
    receipt.policyVersion.trim() === receipt.policyVersion &&
    !/\p{C}/u.test(receipt.policyVersion) &&
    digest(receipt.policyDigest) &&
    isOrigin(receipt.dataOrigin) &&
    isTimestamp(receipt.createdAt) &&
    isTimestamp(receipt.acceptedAt) &&
    isTimestamp(receipt.updatedAt) &&
    sameInstant(receipt.createdAt, receipt.acceptedAt) &&
    sameInstant(receipt.acceptedAt, receipt.updatedAt) &&
    isList(receipt.scopes, isText) &&
    unique(receipt.scopes) &&
    receipt.scopes.includes("child.read") &&
    receipt.scopes.every((scope) => scope !== "audio.read" && !scope.includes("*"))
  );
}

export function isAcceptanceReceipt(value: unknown): value is AcceptanceReceipt {
  return isInvitationAccepted(value) || isFamilyReceipt(value);
}
