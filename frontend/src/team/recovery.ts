import { isUuid, onlyKeys } from "../member-invitations/primitives.ts";

export interface PendingTeamOperation {
  readonly actorId: string;
  readonly orgId: string;
  readonly operationId: string;
  readonly kind: "invite" | "member" | "revoke";
  readonly targetId: string | null;
  readonly expectedRevision: number | null;
}

const storageKey = "shenban.team.pending.v1";

function isPending(value: unknown): value is PendingTeamOperation {
  return (
    typeof value === "object" &&
    value !== null &&
    !Array.isArray(value) &&
    onlyKeys(value, ["actorId", "orgId", "operationId", "kind", "targetId", "expectedRevision"]) &&
    "actorId" in value &&
    isUuid(value.actorId) &&
    "orgId" in value &&
    isUuid(value.orgId) &&
    "operationId" in value &&
    isUuid(value.operationId) &&
    "kind" in value &&
    (value.kind === "invite" || value.kind === "member" || value.kind === "revoke") &&
    "targetId" in value &&
    (value.targetId === null || isUuid(value.targetId)) &&
    "expectedRevision" in value &&
    (value.expectedRevision === null ||
      (typeof value.expectedRevision === "number" &&
        Number.isSafeInteger(value.expectedRevision) &&
        value.expectedRevision > 0))
  );
}

function readPending(
  actorId: string,
  discardMismatchedActor = true,
): readonly PendingTeamOperation[] {
  const raw = sessionStorage.getItem(storageKey);
  if (raw === null) return [];
  let value: unknown;
  try {
    value = JSON.parse(raw);
  } catch {
    sessionStorage.removeItem(storageKey);
    return [];
  }
  const entries: unknown[] = Array.isArray(value) ? value : [value];
  if (
    entries.every(isPending) &&
    new Set(entries.map((entry) => entry.orgId)).size === entries.length
  ) {
    if (entries.every((entry) => entry.actorId === actorId)) return entries;
    if (!discardMismatchedActor) return [];
  }
  sessionStorage.removeItem(storageKey);
  return [];
}

export function loadPending(actorId: string, orgId: string | null): PendingTeamOperation | null {
  try {
    return readPending(actorId).find((operation) => operation.orgId === orgId) ?? null;
  } catch {
    return null;
  }
}

export function pendingInOtherOrganizations(actorId: string, orgId: string | null): number {
  try {
    return readPending(actorId).filter((operation) => operation.orgId !== orgId).length;
  } catch {
    return 0;
  }
}

export function savePending(operation: PendingTeamOperation): void {
  const safe: PendingTeamOperation = {
    actorId: operation.actorId,
    orgId: operation.orgId,
    operationId: operation.operationId,
    kind: operation.kind,
    targetId: operation.targetId,
    expectedRevision: operation.expectedRevision,
  };
  if (!isPending(safe)) throw new TypeError("待核对操作的字段无效");
  const entries = readPending(safe.actorId).filter((entry) => entry.orgId !== safe.orgId);
  sessionStorage.setItem(storageKey, JSON.stringify([...entries, safe]));
}

export function clearPending(operation: PendingTeamOperation): void {
  const pending = readPending(operation.actorId, false);
  const matches = (entry: PendingTeamOperation): boolean =>
    entry.orgId === operation.orgId && entry.operationId === operation.operationId;
  if (!pending.some(matches)) return;
  const entries = pending.filter((entry) => !matches(entry));
  if (entries.length) sessionStorage.setItem(storageKey, JSON.stringify(entries));
  else sessionStorage.removeItem(storageKey);
}
