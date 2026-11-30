import { isPending } from "../contracts.ts";
import type { PendingOperation } from "../contracts.ts";

function storageKey(actorId: string): string {
  return `shenban.children.pending.${actorId}`;
}

export function loadPending(actorId: string): PendingOperation | null {
  try {
    const raw = sessionStorage.getItem(storageKey(actorId));
    if (!raw || raw.length > 512) return null;
    const value: unknown = JSON.parse(raw);
    if (!isPending(value)) return null;
    return { operationId: value.operationId, childId: value.childId, action: value.action };
  } catch {
    return null;
  }
}

export function storePending(actorId: string, value: PendingOperation | null): boolean {
  try {
    if (value)
      sessionStorage.setItem(
        storageKey(actorId),
        JSON.stringify({
          operationId: value.operationId,
          childId: value.childId,
          action: value.action,
        }),
      );
    else sessionStorage.removeItem(storageKey(actorId));
    return true;
  } catch {
    return false;
  }
}
