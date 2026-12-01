import type {
  MemberInvitation,
  MemberInvitationPageMeta,
  MemberInvitationPageOptions,
  MemberInvitationPageResponse,
} from "./contracts.ts";
import { isMemberInvitation } from "./guards.ts";
import {
  cursorMatchesOptions,
  invitationCursor,
  invitationPrecedes,
  isInvitationStatus,
} from "./paging.ts";
import type { InvitationPosition } from "./paging.ts";
import {
  isList,
  isObject,
  isRole,
  isTimestamp,
  isUuid,
  noLaterThan,
  onlyKeys,
  sameInstant,
} from "./primitives.ts";

export function isMemberInvitationPageOptions(
  value: unknown,
): value is MemberInvitationPageOptions {
  if (
    !isObject(value) ||
    !onlyKeys(value, ["orgId", "q", "role", "status", "limit", "cursor"]) ||
    !("orgId" in value) ||
    !isUuid(value.orgId)
  )
    return false;
  return (
    (!("q" in value) ||
      value.q === undefined ||
      (typeof value.q === "string" && [...value.q].length <= 100)) &&
    (!("role" in value) || value.role === undefined || isRole(value.role)) &&
    (!("status" in value) || value.status === undefined || isInvitationStatus(value.status)) &&
    (!("limit" in value) ||
      value.limit === undefined ||
      (typeof value.limit === "number" &&
        Number.isSafeInteger(value.limit) &&
        value.limit >= 1 &&
        value.limit <= 100)) &&
    (!("cursor" in value) || value.cursor === undefined || invitationCursor(value.cursor) !== null)
  );
}

export function isMemberInvitationPageMeta(value: unknown): value is MemberInvitationPageMeta {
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
    value.revision === null &&
    "operationId" in value &&
    value.operationId === null &&
    "hasMore" in value &&
    "nextCursor" in value &&
    ((value.hasMore === false && value.nextCursor === null) ||
      (value.hasMore === true && invitationCursor(value.nextCursor) !== null))
  );
}

export function isMemberInvitationList(value: unknown): value is readonly MemberInvitation[] {
  return isList(value, isMemberInvitation);
}

export function matchesMemberInvitationPage(
  reply: MemberInvitationPageResponse,
  options: MemberInvitationPageOptions,
): boolean {
  const limit = options.limit ?? 20;
  if (reply.data.length > limit) return false;
  const current = options.cursor === undefined ? null : invitationCursor(options.cursor);
  if (options.cursor !== undefined && (current === null || !cursorMatchesOptions(current, options)))
    return false;
  if (reply.meta.hasMore) {
    const next = invitationCursor(reply.meta.nextCursor);
    const last = reply.data.at(-1);
    if (
      reply.data.length !== limit ||
      reply.meta.nextCursor === options.cursor ||
      next === null ||
      !cursorMatchesOptions(next, options) ||
      (current !== null && next.actorId.toLowerCase() !== current.actorId.toLowerCase()) ||
      last === undefined ||
      next.invitationId.toLowerCase() !== last.invitationId.toLowerCase() ||
      !sameInstant(next.createdAt, last.createdAt)
    )
      return false;
  }
  const ids = new Set<string>();
  let previous: InvitationPosition | null = current;
  const origin = reply.data[0]?.dataOrigin;
  for (const invitation of reply.data) {
    const id = invitation.invitationId.toLowerCase();
    if (
      invitation.targetId.toLowerCase() !== options.orgId.toLowerCase() ||
      (options.role !== undefined && invitation.role !== options.role) ||
      (options.status !== undefined && invitation.status !== options.status) ||
      invitation.dataOrigin !== origin ||
      ids.has(id) ||
      (previous !== null && !invitationPrecedes(previous, invitation)) ||
      !noLaterThan(invitation.updatedAt, reply.meta.serverTime) ||
      (invitation.status === "invited" &&
        noLaterThan(invitation.expiresAt, reply.meta.serverTime)) ||
      (invitation.status === "expired" && !noLaterThan(invitation.expiresAt, reply.meta.serverTime))
    )
      return false;
    ids.add(id);
    previous = invitation;
  }
  return true;
}
