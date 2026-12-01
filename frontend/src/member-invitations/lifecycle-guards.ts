import type {
  AcceptMemberInvitationBody,
  InvitationAccepted,
  MemberInvitationMutationMeta,
  RevokeMemberInvitationBody,
} from "./contracts.ts";
import {
  isInputText,
  isObject,
  isOrigin,
  isPositiveInteger,
  isText,
  isTimestamp,
  isUuid,
  onlyKeys,
} from "./primitives.ts";

export function isRevokeMemberInvitationBody(value: unknown): value is RevokeMemberInvitationBody {
  return (
    isObject(value) &&
    onlyKeys(value, ["reason", "expectedRevision"]) &&
    "reason" in value &&
    isInputText(value.reason, 2000) &&
    "expectedRevision" in value &&
    isPositiveInteger(value.expectedRevision) &&
    value.expectedRevision < Number.MAX_SAFE_INTEGER
  );
}

export function isAcceptMemberInvitationBody(value: unknown): value is AcceptMemberInvitationBody {
  return (
    isObject(value) &&
    onlyKeys(value, ["token", "identityProofRef"]) &&
    "token" in value &&
    isText(value.token) &&
    /^[A-Za-z0-9_-]{32,128}$/.test(value.token) &&
    "identityProofRef" in value &&
    isText(value.identityProofRef) &&
    [...value.identityProofRef].length <= 256
  );
}

export function isInvitationAccepted(value: unknown): value is InvitationAccepted {
  return (
    isObject(value) &&
    onlyKeys(value, [
      "invitationId",
      "membershipId",
      "targetType",
      "targetId",
      "acceptedBy",
      "status",
      "acceptedAt",
      "operationId",
      "invitationRevision",
      "dataOrigin",
    ]) &&
    "invitationId" in value &&
    isUuid(value.invitationId) &&
    "membershipId" in value &&
    isUuid(value.membershipId) &&
    "targetType" in value &&
    value.targetType === "organization" &&
    "targetId" in value &&
    isUuid(value.targetId) &&
    "acceptedBy" in value &&
    isUuid(value.acceptedBy) &&
    "status" in value &&
    value.status === "accepted" &&
    "acceptedAt" in value &&
    isTimestamp(value.acceptedAt) &&
    "operationId" in value &&
    isUuid(value.operationId) &&
    "invitationRevision" in value &&
    isPositiveInteger(value.invitationRevision) &&
    "dataOrigin" in value &&
    isOrigin(value.dataOrigin)
  );
}

export function isInvitationMutationMeta(value: unknown): value is MemberInvitationMutationMeta {
  return (
    isObject(value) &&
    onlyKeys(value, [
      "requestId",
      "serverTime",
      "revision",
      "nextCursor",
      "hasMore",
      "operationId",
    ]) &&
    "requestId" in value &&
    isUuid(value.requestId) &&
    "serverTime" in value &&
    isTimestamp(value.serverTime) &&
    "revision" in value &&
    isPositiveInteger(value.revision) &&
    "operationId" in value &&
    isUuid(value.operationId) &&
    "nextCursor" in value &&
    value.nextCursor === null &&
    "hasMore" in value &&
    value.hasMore === false
  );
}
