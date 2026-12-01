import { isInvitationId } from "./contracts.ts";
import type { AcceptanceReference } from "./contracts.ts";

interface SavedAcceptance extends AcceptanceReference {
  readonly userId: string;
}

const key = "shenban.invitation.acceptance.v1";

export function clearReference(): void {
  try {
    sessionStorage.removeItem(key);
  } catch {
    return;
  }
}

export function saveReference(userId: string, reference: AcceptanceReference): void {
  const saved: SavedAcceptance = { userId, ...reference };
  sessionStorage.setItem(key, JSON.stringify(saved));
}

export function loadReference(userId: string): AcceptanceReference | null {
  try {
    const raw = sessionStorage.getItem(key);
    if (!raw) return null;
    const value: unknown = JSON.parse(raw);
    if (
      typeof value === "object" &&
      value !== null &&
      "userId" in value &&
      value.userId === userId &&
      "operationId" in value &&
      typeof value.operationId === "string" &&
      isInvitationId(value.operationId) &&
      "invitationId" in value &&
      typeof value.invitationId === "string" &&
      isInvitationId(value.invitationId)
    )
      return { operationId: value.operationId, invitationId: value.invitationId };
    clearReference();
  } catch {
    return null;
  }
  return null;
}
