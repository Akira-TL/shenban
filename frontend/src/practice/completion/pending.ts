import { isRevision, isTimestamp, isUuid, onlyKeys } from "../../grants/api/primitives.ts";
import { object } from "../../plans/contracts.ts";
import type { CompletionCommand, CompletionScope } from "./api.ts";

export interface PendingCompletion {
  readonly command: CompletionCommand;
  readonly saved: boolean;
}

const retained = new Map<string, CompletionCommand>();

function key(scope: CompletionScope): string {
  const { sessionId, childId, trainingSessionId, contentVersionId, taskInstanceId } = scope;
  const parts = [sessionId, childId, trainingSessionId, contentVersionId, taskInstanceId ?? "free"];
  return `shenban.training-completion.v1/${parts.join("/").toLowerCase()}`;
}

function command(value: unknown): value is CompletionCommand {
  return (
    object(value) &&
    onlyKeys(value, ["operationId", "expectedRevision", "endedAt"]) &&
    isUuid(value.operationId) &&
    isRevision(value.expectedRevision) &&
    isTimestamp(value.endedAt) &&
    value.endedAt.endsWith("Z")
  );
}

export function readPending(scope: CompletionScope): PendingCompletion | null {
  const storageKey = key(scope);
  const current = retained.get(storageKey);
  if (current) return { command: current, saved: false };
  try {
    const raw = sessionStorage.getItem(storageKey);
    if (raw === null) return null;
    const saved: unknown = JSON.parse(raw);
    if (command(saved)) return { command: saved, saved: true };
  } catch {
    return null;
  }
  return null;
}

export function keepPending(scope: CompletionScope, value: CompletionCommand): PendingCompletion {
  const storageKey = key(scope);
  try {
    sessionStorage.setItem(storageKey, JSON.stringify(value));
    retained.delete(storageKey);
    return { command: value, saved: true };
  } catch {
    retained.set(storageKey, value);
    return { command: value, saved: false };
  }
}

export function clearPending(scope: CompletionScope): void {
  const storageKey = key(scope);
  retained.delete(storageKey);
  try {
    sessionStorage.removeItem(storageKey);
  } catch {}
}
