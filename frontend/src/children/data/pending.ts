import { isPending } from "../contracts.ts";
import type { PendingOperation } from "../contracts.ts";

const storageKey = "shenban.children.pending";

export function loadPending(): PendingOperation | null {
  try {
    const raw = sessionStorage.getItem(storageKey);
    if (!raw || raw.length > 512) return null;
    const value: unknown = JSON.parse(raw);
    if (!isPending(value)) return null;
    return { operationId: value.operationId, childId: value.childId, action: value.action };
  } catch {
    return null;
  }
}

export function storePending(value: PendingOperation | null): boolean {
  try {
    if (value)
      sessionStorage.setItem(
        storageKey,
        JSON.stringify({
          operationId: value.operationId,
          childId: value.childId,
          action: value.action,
        }),
      );
    else sessionStorage.removeItem(storageKey);
    return true;
  } catch {
    return false;
  }
}
