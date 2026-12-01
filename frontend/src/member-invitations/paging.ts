import type { InvitationStatus, MemberInvitationPageOptions, MemberRole } from "./contracts.ts";
import {
  isObject,
  isRole,
  isTimestamp,
  isUuid,
  noLaterThan,
  normalizedText,
  onlyKeys,
  sameInstant,
} from "./primitives.ts";

interface InvitationFilters {
  readonly q: string;
  readonly role: MemberRole | null;
  readonly status: InvitationStatus | null;
}

export interface InvitationPosition {
  readonly createdAt: string;
  readonly invitationId: string;
}

export interface InvitationCursor extends InvitationPosition {
  readonly actorId: string;
  readonly orgId: string;
  readonly filters: InvitationFilters;
}

export function isInvitationStatus(value: unknown): value is InvitationStatus {
  return value === "invited" || value === "accepted" || value === "expired" || value === "revoked";
}

function isInvitationFilters(value: unknown): value is InvitationFilters {
  return (
    isObject(value) &&
    onlyKeys(value, ["q", "role", "status"]) &&
    "q" in value &&
    typeof value.q === "string" &&
    [...value.q].length <= 100 &&
    value.q === normalizedText(value.q) &&
    "role" in value &&
    (value.role === null || isRole(value.role)) &&
    "status" in value &&
    (value.status === null || isInvitationStatus(value.status))
  );
}

function isInvitationCursor(value: unknown): value is InvitationCursor {
  return (
    isObject(value) &&
    onlyKeys(value, ["actorId", "orgId", "filters", "createdAt", "invitationId"]) &&
    "actorId" in value &&
    isUuid(value.actorId) &&
    "orgId" in value &&
    isUuid(value.orgId) &&
    "filters" in value &&
    isInvitationFilters(value.filters) &&
    "createdAt" in value &&
    isTimestamp(value.createdAt) &&
    "invitationId" in value &&
    isUuid(value.invitationId)
  );
}

export function invitationCursor(value: unknown): InvitationCursor | null {
  if (
    typeof value !== "string" ||
    value.length === 0 ||
    value.length > 2048 ||
    !/^[A-Za-z0-9_-]+={0,2}$/.test(value)
  )
    return null;
  try {
    const decoded = atob(value.replace(/-/g, "+").replace(/_/g, "/"));
    const bytes = Uint8Array.from(decoded, (character) => character.charCodeAt(0));
    const cursor: unknown = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes));
    return isInvitationCursor(cursor) ? cursor : null;
  } catch {
    return null;
  }
}

export function cursorMatchesOptions(
  cursor: InvitationCursor,
  options: MemberInvitationPageOptions,
): boolean {
  return (
    cursor.orgId.toLowerCase() === options.orgId.toLowerCase() &&
    cursor.filters.q === normalizedText(options.q ?? "") &&
    cursor.filters.role === (options.role ?? null) &&
    cursor.filters.status === (options.status ?? null)
  );
}

export function invitationPrecedes(first: InvitationPosition, second: InvitationPosition): boolean {
  if (sameInstant(first.createdAt, second.createdAt))
    return first.invitationId.toLowerCase() > second.invitationId.toLowerCase();
  return noLaterThan(second.createdAt, first.createdAt);
}
