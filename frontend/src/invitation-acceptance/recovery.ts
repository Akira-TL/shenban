import { isInvitationId } from "./contracts.ts";
import type { AcceptanceReference } from "./contracts.ts";
import { sameId } from "../grants/api/primitives.ts";

interface SavedAcceptance extends AcceptanceReference {
  readonly userId: string;
}

const key = "shenban.invitation.acceptance.v1";

function isSaved(value: unknown): value is SavedAcceptance {
  return (
    typeof value === "object" &&
    value !== null &&
    Object.keys(value).length === 3 &&
    "userId" in value &&
    typeof value.userId === "string" &&
    isInvitationId(value.userId) &&
    "operationId" in value &&
    typeof value.operationId === "string" &&
    isInvitationId(value.operationId) &&
    "invitationId" in value &&
    typeof value.invitationId === "string" &&
    isInvitationId(value.invitationId)
  );
}

function saved(): SavedAcceptance[] {
  const raw = sessionStorage.getItem(key);
  if (!raw) return [];
  try {
    const value: unknown = JSON.parse(raw);
    const entries: readonly unknown[] = Array.isArray(value) ? value : [value];
    return entries.filter(isSaved);
  } catch {
    return [];
  }
}

function store(entries: readonly SavedAcceptance[]): void {
  if (entries.length === 0) sessionStorage.removeItem(key);
  else sessionStorage.setItem(key, JSON.stringify(entries.length === 1 ? entries[0] : entries));
}

export function clearReference(userId: string, reference?: AcceptanceReference): void {
  try {
    store(
      saved().filter(
        (entry) =>
          !sameId(entry.userId, userId) ||
          (reference !== undefined &&
            !(
              sameId(entry.invitationId, reference.invitationId) &&
              sameId(entry.operationId, reference.operationId)
            )),
      ),
    );
  } catch {
    return;
  }
}

export function saveReference(userId: string, reference: AcceptanceReference): void {
  const entries = saved().filter(
    (entry) =>
      !(sameId(entry.userId, userId) && sameId(entry.invitationId, reference.invitationId)),
  );
  store([
    ...entries,
    { userId, invitationId: reference.invitationId, operationId: reference.operationId },
  ]);
}

export function loadReference(userId: string, invitationId?: string): AcceptanceReference | null {
  try {
    const entry = saved().findLast(
      (item) =>
        sameId(item.userId, userId) &&
        (invitationId === undefined || sameId(item.invitationId, invitationId)),
    );
    return entry ? { invitationId: entry.invitationId, operationId: entry.operationId } : null;
  } catch {
    return null;
  }
}
