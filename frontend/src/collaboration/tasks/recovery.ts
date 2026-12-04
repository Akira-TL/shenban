import { isUuid, sameId } from "../../grants/api/primitives.ts";
import type { Scope, TaskOperationReference } from "./api.ts";

const memory = new Map<string, string>();

function prefix(scope: Scope): string {
  const user = scope.userId.toLowerCase();
  const organization = scope.orgId.toLowerCase();
  const group = scope.groupId?.toLowerCase() ?? "";
  return `shenban.collaboration-operations.v1:${user}:${organization}:${group}:`;
}

function storageKey(scope: Scope, reference: TaskOperationReference): string {
  return `${prefix(scope)}${reference.childId.toLowerCase()}:${reference.operationId.toLowerCase()}`;
}

export function rememberTaskOperation(scope: Scope, reference: TaskOperationReference): boolean {
  const key = storageKey(scope, reference);
  const value = reference.collaborationId?.toLowerCase() ?? "";
  try {
    sessionStorage.setItem(key, value);
    memory.delete(key);
    return true;
  } catch {
    memory.set(key, value);
    return false;
  }
}

export function clearTaskOperation(scope: Scope, reference: TaskOperationReference): void {
  const key = storageKey(scope, reference);
  const value = reference.collaborationId?.toLowerCase() ?? "";
  if (memory.get(key) === value) memory.delete(key);
  try {
    if (sessionStorage.getItem(key) === value) sessionStorage.removeItem(key);
  } catch {
    return;
  }
}

export function pendingTaskOperations(scope: Scope): TaskOperationReference[] {
  const namespace = prefix(scope);
  const entries = new Map(memory);
  try {
    for (let index = 0; index < sessionStorage.length; index += 1) {
      const key = sessionStorage.key(index);
      if (!key?.startsWith(namespace)) continue;
      const value = sessionStorage.getItem(key);
      if (value !== null) entries.set(key, value);
    }
  } catch {}
  const operations: TaskOperationReference[] = [];
  for (const [key, value] of entries) {
    if (!key.startsWith(namespace)) continue;
    const [childId, operationId, extra] = key.slice(namespace.length).split(":");
    if (
      extra !== undefined ||
      !isUuid(childId) ||
      !isUuid(operationId) ||
      (scope.childId && !sameId(childId, scope.childId)) ||
      (value !== "" && !isUuid(value))
    )
      continue;
    operations.push({ childId, operationId, collaborationId: value || null });
  }
  return operations;
}
