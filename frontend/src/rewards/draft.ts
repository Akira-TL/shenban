import { isUuid, sameId } from "../grants/api/primitives.ts";
import { object } from "../plans/contracts.ts";
import type { RewardScope } from "./api.ts";
import {
  code,
  isExchangeInput,
  isOutfit,
  type ExchangeInput,
  type Outfit,
  outfitCategories,
  sameSlots,
  type Slots,
  slots,
} from "./models.ts";

const DRAFT = "shenban.outfit-draft";
const EXCHANGE = "shenban.exchange-pending";
export interface Draft {
  readonly base: Outfit;
  readonly slots: Slots;
  readonly category: string;
  readonly slotFilter?: string;
  readonly browseItemId?: string;
  readonly key?: string;
}
export interface PendingExchange {
  readonly body: ExchangeInput;
  readonly key: string;
}

function stored<T>(
  key: string,
  scope: RewardScope,
  guard: (value: unknown) => value is T,
): T | null {
  try {
    const value: unknown = JSON.parse(sessionStorage.getItem(key) ?? "null");
    if (!object(value)) return null;
    if (
      !isUuid(value.childId) ||
      !sameId(value.childId, scope.childId) ||
      !isUuid(value.sessionId) ||
      !sameId(value.sessionId, scope.sessionId) ||
      !guard(value.data)
    ) {
      sessionStorage.removeItem(key);
      return null;
    }
    return value.data;
  } catch {
    return null;
  }
}

function remember(key: string, scope: RewardScope, data: Draft | PendingExchange): void {
  try {
    sessionStorage.setItem(
      key,
      JSON.stringify({ childId: scope.childId, sessionId: scope.sessionId, data }),
    );
  } catch {}
}

function remove(key: string): void {
  try {
    sessionStorage.removeItem(key);
  } catch {}
}

export function wardrobeDraft(scope: RewardScope, outfit: Outfit): Draft {
  const initial = { base: outfit, slots: outfit.slots, category: "" };
  if (scope.signal.aborted) return initial;
  const previous = stored(
    DRAFT,
    scope,
    (value): value is Draft =>
      object(value) &&
      isOutfit(value.base) &&
      slots(value.slots) &&
      typeof value.category === "string" &&
      (value.category === "" || Object.hasOwn(outfitCategories, value.category)) &&
      (value.slotFilter === undefined || code(value.slotFilter)) &&
      (value.browseItemId === undefined || code(value.browseItemId)) &&
      (value.key === undefined || isUuid(value.key)),
  );
  if (!previous) return initial;
  if (previous.key || !sameSlots(previous.slots, previous.base.slots)) return previous;
  return { ...previous, base: outfit, slots: outfit.slots };
}

export function writeDraft(scope: RewardScope, draft: Draft): void {
  if (!scope.signal.aborted) remember(DRAFT, scope, draft);
}

export function removeDraft(): void {
  remove(DRAFT);
}

export function pendingExchange(scope: RewardScope): PendingExchange | null {
  return stored(
    EXCHANGE,
    scope,
    (value): value is PendingExchange =>
      object(value) && isExchangeInput(value.body) && isUuid(value.key),
  );
}

export function writeExchange(scope: RewardScope, pending: PendingExchange): void {
  remember(EXCHANGE, scope, pending);
}

export function removeExchange(): void {
  remove(EXCHANGE);
}

export function clearLocal(): void {
  removeDraft();
  removeExchange();
}
