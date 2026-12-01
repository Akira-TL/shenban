import {
  isList,
  isObject,
  isPositiveInteger,
  isUuid,
  onlyKeys,
  sameId,
  unique,
} from "../api/primitives.ts";
import type { FamilyScope } from "../flow/state.ts";
import type { PendingRevocation } from "./model.ts";

export function isPending(value: unknown): value is PendingRevocation {
  return (
    isObject(value) &&
    onlyKeys(value, ["kind", "targetId", "operationId", "expectedRevision"]) &&
    "kind" in value &&
    (value.kind === "relationship" || value.kind === "invitation") &&
    "targetId" in value &&
    isUuid(value.targetId) &&
    "operationId" in value &&
    isUuid(value.operationId) &&
    "expectedRevision" in value &&
    isPositiveInteger(value.expectedRevision) &&
    value.expectedRevision < Number.MAX_SAFE_INTEGER
  );
}

function key(scope: FamilyScope): string {
  if (!isUuid(scope.userId) || !isUuid(scope.childId)) throw new Error("无法核对当前账号和孩子。");
  return `shenban.family-revocations.v1.${scope.userId.toLowerCase()}.${scope.childId.toLowerCase()}`;
}

function sameEntry(a: PendingRevocation, b: PendingRevocation): boolean {
  return (
    a.kind === b.kind &&
    sameId(a.targetId, b.targetId) &&
    sameId(a.operationId, b.operationId) &&
    a.expectedRevision === b.expectedRevision
  );
}

export function pendingFor(scope: FamilyScope): readonly PendingRevocation[] {
  const raw = sessionStorage.getItem(key(scope));
  if (raw === null) return [];
  const value: unknown = JSON.parse(raw);
  if (
    !isList(value, isPending) ||
    !unique(value.map((item) => item.operationId.toLowerCase())) ||
    !unique(value.map((item) => `${item.kind}/${item.targetId.toLowerCase()}`))
  )
    throw new Error("本机保存的原操作标识不完整。");
  return value;
}

export function remember(scope: FamilyScope, pending: PendingRevocation): void {
  if (!isPending(pending)) throw new Error("撤销标识无效。");
  const entries = pendingFor(scope);
  const previous = entries.find(
    (item) =>
      sameId(item.operationId, pending.operationId) ||
      (item.kind === pending.kind && sameId(item.targetId, pending.targetId)),
  );
  if (previous && !sameEntry(pending, previous)) throw new Error("这个对象还有撤销操作待核对。");
  if (!previous) sessionStorage.setItem(key(scope), JSON.stringify([...entries, pending]));
}

export function forget(scope: FamilyScope, pending: PendingRevocation): void {
  const entries = pendingFor(scope);
  const remaining = entries.filter((item) => !sameEntry(item, pending));
  if (remaining.length === entries.length) return;
  if (remaining.length) sessionStorage.setItem(key(scope), JSON.stringify(remaining));
  else sessionStorage.removeItem(key(scope));
}
