import { isUuid, sameId } from "../grants/api/primitives.ts";
import { object } from "../plans/contracts.ts";
import type { RewardScope } from "./api.ts";
import {
  code,
  isExchangeInput,
  isOutfit,
  type ExchangeInput,
  type Outfit,
  type OutfitCategory,
  outfitCategories,
  sameSlots,
  type Slots,
  slots,
} from "./models.ts";

const DRAFT = "shenban.outfit-draft";
const EXCHANGE = "shenban.exchange-pending";
type WardrobeCategory = "" | OutfitCategory;

export interface CategorySelection {
  readonly slotFilter?: string;
  readonly browseItemId?: string;
}

export interface Draft {
  readonly base: Outfit;
  readonly slots: Slots;
  readonly category: WardrobeCategory;
  readonly selections: Readonly<Partial<Record<WardrobeCategory, CategorySelection>>>;
  readonly key?: string;
}

type StoredDraft = Omit<Draft, "selections"> &
  CategorySelection & {
    readonly selections?: Draft["selections"];
  };

export interface PendingExchange {
  readonly body: ExchangeInput;
  readonly key: string;
}

function stored<T>(
  key: string,
  scope: RewardScope,
  guard: (value: unknown) => value is T,
  removeMismatch = true,
): T | null {
  if (scope.signal.aborted) return null;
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
      if (removeMismatch) sessionStorage.removeItem(key);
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

export function isWardrobeCategory(value: unknown): value is WardrobeCategory {
  return value === "" || (typeof value === "string" && Object.hasOwn(outfitCategories, value));
}

function isCategorySelection(value: unknown): value is CategorySelection {
  return (
    object(value) &&
    (value.slotFilter === undefined || code(value.slotFilter)) &&
    (value.browseItemId === undefined || code(value.browseItemId))
  );
}

function isStoredDraft(value: unknown): value is StoredDraft {
  return (
    object(value) &&
    isOutfit(value.base) &&
    slots(value.slots) &&
    isWardrobeCategory(value.category) &&
    (value.key === undefined || isUuid(value.key)) &&
    isCategorySelection(value) &&
    (value.selections === undefined ||
      (object(value.selections) &&
        Object.entries(value.selections).every(
          ([category, selection]) => isWardrobeCategory(category) && isCategorySelection(selection),
        )))
  );
}

export function wardrobeDraft(scope: RewardScope, outfit: Outfit): Draft {
  const initial: Draft = { base: outfit, slots: outfit.slots, category: "", selections: {} };
  if (scope.signal.aborted) return initial;
  const previous = stored(DRAFT, scope, isStoredDraft);
  if (!previous) return initial;
  const { selections, slotFilter, browseItemId, ...draft } = previous;
  const restored: Draft = {
    ...draft,
    selections: selections ?? { [draft.category]: { slotFilter, browseItemId } },
  };
  if (restored.key || !sameSlots(restored.slots, restored.base.slots)) return restored;
  return { ...restored, base: outfit, slots: outfit.slots };
}

export function writeDraft(scope: RewardScope, draft: Draft): void {
  if (!scope.signal.aborted) remember(DRAFT, scope, draft);
}

export function removeDraft(): void {
  remove(DRAFT);
}

export function pendingExchange(
  scope: RewardScope,
  { discardMismatch = false } = {},
): PendingExchange | null {
  return stored(
    EXCHANGE,
    scope,
    (value): value is PendingExchange =>
      object(value) && isExchangeInput(value.body) && isUuid(value.key),
    discardMismatch,
  );
}

export function writeExchange(scope: RewardScope, pending: PendingExchange): void {
  if (!scope.signal.aborted) remember(EXCHANGE, scope, pending);
}

export function removeExchange(scope: RewardScope, key: string): void {
  if (pendingExchange(scope)?.key === key) remove(EXCHANGE);
}

export function clearLocal(): void {
  removeDraft();
  remove(EXCHANGE);
}
