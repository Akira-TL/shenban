import { isObject, isPositiveInteger, isUuid } from "../../member-invitations/primitives.ts";
import { CollectionError } from "../api.ts";
import { adaptationStatus } from "./api.ts";
import type { JobAction, Operation } from "./contracts.ts";

const prefix = "shenban:recognition-adaptation:";
const memory = new Map<string, string>();

export class AdaptationRecovery<K extends "build" | JobAction> {
  private readonly storageKey: string;

  constructor(
    sessionId: string,
    childId: string,
    resource: string,
    private readonly kinds: K[],
  ) {
    this.storageKey = `${prefix}${sessionId}:${childId}:${resource}`.toLowerCase();
  }

  get pending(): Operation<K> | null {
    try {
      const stored = memory.get(this.storageKey) ?? sessionStorage.getItem(this.storageKey);
      const value: unknown = stored ? JSON.parse(stored) : null;
      if (!isObject(value) || !("kind" in value)) return null;
      const kind = this.kinds.find((entry) => entry === value.kind);
      if (
        kind &&
        "key" in value &&
        isUuid(value.key) &&
        "expectedRevision" in value &&
        isPositiveInteger(value.expectedRevision)
      )
        return { kind, key: value.key, expectedRevision: value.expectedRevision };
    } catch {}
    return null;
  }

  set pending(operation: Operation<K> | null) {
    if (operation) {
      const encoded = JSON.stringify(operation);
      memory.set(this.storageKey, encoded);
      try {
        sessionStorage.setItem(this.storageKey, encoded);
      } catch {}
    } else {
      memory.delete(this.storageKey);
      try {
        sessionStorage.removeItem(this.storageKey);
      } catch {}
    }
  }
}

export function clearAdaptationRecovery(childId?: string): void {
  const child = childId?.toLowerCase();
  const matches = (key: string) =>
    key.startsWith(prefix) &&
    (child === undefined || key.slice(prefix.length).split(":", 2)[1] === child);
  for (const key of memory.keys()) if (matches(key)) memory.delete(key);
  try {
    for (let index = sessionStorage.length - 1; index >= 0; index--) {
      const key = sessionStorage.key(index);
      if (key && matches(key)) sessionStorage.removeItem(key);
    }
  } catch {}
}

export function outcomeUnknown(error: unknown, recovering: boolean, received: boolean): boolean {
  if (received) return true;
  if ([409, 422].includes(adaptationStatus(error))) return false;
  return recovering || (error instanceof CollectionError && error.outcomeUnknown);
}
