import { isObject, isUuid, sameId } from "../grants/api/primitives.ts";
import { boundChild } from "../practice/api/transport.ts";
import { claim, RewardError, type RewardScope } from "./api.ts";
import type { Badge, Level } from "./models.ts";

interface PendingCelebration {
  readonly celebrationId: string;
  readonly operationId: string;
  readonly expiresAt: number;
  readonly presenting?: true;
}

interface Presenter {
  readonly visible: () => boolean;
  readonly present: () => boolean;
}

const pendingClaims = "pending";
const pageClaims = new Map<string, PendingCelebration>();
const badgeChecks = new Map<string, Promise<ClaimResult>>();
const cancelledPresentations = new Map<string, PendingCelebration>();
const displayedClaims = new Set<string>();

type ClaimResult = "show" | "deferred" | "none";

function isPending(value: unknown): value is PendingCelebration {
  return (
    isObject(value) &&
    "celebrationId" in value &&
    isUuid(value.celebrationId) &&
    "operationId" in value &&
    isUuid(value.operationId) &&
    "expiresAt" in value &&
    typeof value.expiresAt === "number" &&
    Number.isFinite(value.expiresAt) &&
    (!("presenting" in value) || value.presenting === true)
  );
}

function openClaims(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open("shenban-badge-celebrations", 1);
    let blocked = false;
    request.onupgradeneeded = () => {
      request.result.createObjectStore(pendingClaims).createIndex("expiresAt", "expiresAt");
    };
    request.onblocked = () => {
      blocked = true;
      reject(new RewardError("暂时无法打开本机庆祝记录。", 0));
    };
    request.onerror = () => reject(request.error);
    request.onsuccess = () => {
      const database = request.result;
      if (blocked) database.close();
      else {
        database.onversionchange = () => database.close();
        resolve(database);
      }
    };
  });
}

function updatePending<T>(
  database: IDBDatabase,
  key: string,
  signal: AbortSignal | undefined,
  update: (store: IDBObjectStore, existing: PendingCelebration | null) => T,
  mode: IDBTransactionMode = "readwrite",
): Promise<T> {
  signal?.throwIfAborted();
  return new Promise((resolve, reject) => {
    const transaction = database.transaction(pendingClaims, mode);
    const store = transaction.objectStore(pendingClaims);
    const read = store.get(key);
    let result: T;
    let failure: unknown;
    const abort = () => {
      try {
        transaction.abort();
      } catch {}
    };
    signal?.addEventListener("abort", abort, { once: true });
    transaction.onabort = () => {
      signal?.removeEventListener("abort", abort);
      reject(signal?.aborted ? signal.reason : (failure ?? transaction.error));
    };
    transaction.oncomplete = () => {
      signal?.removeEventListener("abort", abort);
      resolve(result);
    };
    read.onsuccess = () => {
      try {
        const value: unknown = read.result;
        result = update(store, isPending(value) ? value : null);
      } catch (error) {
        failure = error;
        abort();
      }
    };
  });
}

function pruneExpired(store: IDBObjectStore, currentKey: string, serverTime: number): void {
  const expired = store.index("expiresAt").getAllKeys(IDBKeyRange.upperBound(serverTime));
  expired.onsuccess = () => {
    for (const key of expired.result) if (key !== currentKey) store.delete(key);
  };
}

export function claimUnavailable(error: unknown): error is RewardError {
  return (
    error instanceof RewardError &&
    ((error.status === 404 && error.code === "RESOURCE_NOT_FOUND") ||
      (error.status === 409 && error.code === "IDEMPOTENCY_MISMATCH"))
  );
}

function selectPending(
  existing: PendingCelebration | null,
  identifier: string | null,
  now: number,
  expiresAt: number,
): PendingCelebration | null {
  if (
    existing &&
    existing.expiresAt > now &&
    (!identifier || sameId(existing.celebrationId, identifier))
  )
    return existing;
  return identifier
    ? { celebrationId: identifier, operationId: crypto.randomUUID(), expiresAt }
    : null;
}

function presentation(show: boolean, operationId: string, presenter?: Presenter): ClaimResult {
  if (!show || displayedClaims.has(operationId)) return "none";
  if (document.hidden || presenter?.visible() === false) return "deferred";
  return "show";
}

async function claimPending(
  scope: RewardScope,
  pending: PendingCelebration,
  consume: (show: boolean) => ClaimResult | Promise<ClaimResult>,
): Promise<ClaimResult> {
  try {
    const show = await claim(scope, pending.celebrationId, pending.operationId);
    return await consume(show);
  } catch (error) {
    if (!scope.signal.aborted && claimUnavailable(error)) await consume(false);
    throw error;
  }
}

async function claimInPage(
  scope: RewardScope,
  binding: string,
  identifier: string | null,
  presenter: Presenter,
): Promise<ClaimResult> {
  if (!identifier && !pageClaims.has(binding)) return "none";
  const { meta } = await boundChild(scope.signal, scope);
  const now = Date.parse(meta.serverTime);
  for (const [key, pending] of pageClaims) {
    if (pending.expiresAt <= now) pageClaims.delete(key);
  }
  const pending = selectPending(
    pageClaims.get(binding) ?? null,
    identifier,
    now,
    Date.parse(meta.sessionExpiresAt),
  );
  if (!pending) return "none";
  pageClaims.set(binding, pending);
  if (!presenter.visible()) return "deferred";
  return claimPending(scope, pending, (show) => {
    if (scope.signal.aborted || pageClaims.get(binding) !== pending) return "none";
    const result = presentation(show, pending.operationId, presenter);
    if (result === "show") {
      if (!presenter.present()) return "deferred";
      displayedClaims.add(pending.operationId);
    }
    if (result !== "deferred") pageClaims.delete(binding);
    return result;
  });
}

export async function claimBadgeCelebration(
  scope: RewardScope,
  badge: Badge,
  presenter: Presenter,
): Promise<ClaimResult> {
  if (!badge.unlockedAt || badge.retired) return "none";
  const binding = celebrationBinding(scope, [badge.badgeId, badge.ruleVersionId]);
  const previous = badgeChecks.get(binding);
  const run = () => claimOnce(scope, badge.celebrationId, binding, presenter);
  const checking = previous ? previous.then(run, run) : run();
  badgeChecks.set(binding, checking);
  try {
    return await checking;
  } finally {
    if (badgeChecks.get(binding) === checking) badgeChecks.delete(binding);
  }
}

export async function claimLevelCelebration(
  scope: RewardScope,
  level: Level,
  ruleVersionId: string,
): Promise<boolean> {
  const binding = celebrationBinding(scope, ["level", level.level, ruleVersionId]);
  return (await claimOnce(scope, level.celebrationId, binding)) === "show";
}

function celebrationBinding(scope: RewardScope, resource: readonly (string | number)[]): string {
  return JSON.stringify([scope.sessionId.toLowerCase(), scope.childId.toLowerCase(), ...resource]);
}

async function claimOnce(
  scope: RewardScope,
  identifier: string | null,
  binding: string,
  presenter?: Presenter,
): Promise<ClaimResult> {
  const { signal } = scope;
  signal.throwIfAborted();
  if (presenter && pageClaims.has(binding))
    return claimInPage(scope, binding, identifier, presenter);
  let database: IDBDatabase;
  let key: string;
  try {
    const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(binding));
    key = Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
    signal.throwIfAborted();
    database = await openClaims();
  } catch {
    signal.throwIfAborted();
    if (presenter) return claimInPage(scope, binding, identifier, presenter);
    return identifier && (await claim(scope, identifier)) ? "show" : "none";
  }
  try {
    if (
      !identifier &&
      !(await updatePending(database, key, signal, (_, existing) => existing, "readonly"))
    ) {
      cancelledPresentations.delete(binding);
      return "none";
    }
    const { meta } = await boundChild(signal, scope);
    const cancelled = cancelledPresentations.get(binding);
    const pending = await updatePending(database, key, signal, (store, existing) => {
      const now = Date.parse(meta.serverTime);
      pruneExpired(store, key, now);
      const original =
        existing?.presenting && existing.operationId === cancelled?.operationId
          ? cancelled
          : existing;
      const operation = selectPending(
        original ?? null,
        identifier,
        now,
        Date.parse(meta.sessionExpiresAt),
      );
      if (!operation) store.delete(key);
      else if (operation !== existing) store.put(operation, key);
      return operation;
    });
    if (cancelled) cancelledPresentations.delete(binding);
    if (!pending || pending.presenting) return "none";
    if (presenter?.visible() === false) return "deferred";
    const consume = async (show: boolean): Promise<ClaimResult> => {
      const result = await updatePending<ClaimResult>(database, key, signal, (store, current) => {
        if (
          signal.aborted ||
          !current ||
          current.operationId !== pending.operationId ||
          current.presenting
        )
          return "none";
        const decision = presentation(show, pending.operationId, presenter);
        if (decision === "show" && presenter) store.put({ ...current, presenting: true }, key);
        else if (decision !== "deferred") store.delete(key);
        return decision;
      });
      if (result !== "show" || !presenter) return result;
      const shown = !signal.aborted && presenter.present();
      if (shown) displayedClaims.add(pending.operationId);
      else cancelledPresentations.set(binding, pending);
      await updatePending(database, key, undefined, (store, current) => {
        if (!current || current.operationId !== pending.operationId || !current.presenting) return;
        if (shown) store.delete(key);
        else store.put(pending, key);
      });
      if (!shown) cancelledPresentations.delete(binding);
      return shown ? "show" : "deferred";
    };
    return await claimPending(scope, pending, consume);
  } finally {
    database.close();
  }
}
