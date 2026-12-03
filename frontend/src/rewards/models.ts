import { isTimestamp, isUuid } from "../grants/api/primitives.ts";
import { object } from "../plans/contracts.ts";

export type Slots = Readonly<Record<string, string>>;
export type TrainingRewardStatus =
  "credited" | "pending" | "ineligible" | "daily_limit" | "unavailable";

export function isTrainingRewardStatus(value: unknown): value is TrainingRewardStatus {
  return (
    value === "credited" ||
    value === "pending" ||
    value === "ineligible" ||
    value === "daily_limit" ||
    value === "unavailable"
  );
}

export const outfitCategories = {
  clothing: "服饰",
  accessory: "饰品",
  effect: "特效",
  scene: "场景",
};
export const badgeCategories = {
  expression: "表达",
  persistence: "坚持",
  progress: "进步",
  special: "特别",
};
export const shopGroups = {
  recommended: "推荐",
  popular: "热门",
  limited: "限定",
};
export type OutfitCategory = keyof typeof outfitCategories;
export type BadgeCategory = keyof typeof badgeCategories;
export type ShopGroup = keyof typeof shopGroups;

export interface Price {
  readonly stars: number;
  readonly version: string;
  readonly expiresAt: string;
}

export interface Item {
  readonly itemId: string;
  readonly name: string;
  readonly category: OutfitCategory;
  readonly slot: string;
  readonly slotName: string;
  readonly layer: number;
  readonly conflictsWith: readonly string[];
  readonly assetId: string | null;
  readonly shopGroups: readonly ShopGroup[];
  readonly price: Price | null;
}

export interface Outfit {
  readonly slots: Slots;
  readonly revision: number;
}

export interface LedgerEntry {
  readonly entryId: string;
  readonly sourceEventId: string;
  readonly ruleVersionId: string;
  readonly kind: "training" | "exchange";
  readonly delta: number;
  readonly balanceAfter: number;
  readonly growthDelta: number;
  readonly createdAt: string;
}

export interface Level {
  readonly level: number;
  readonly name: string;
  readonly growth: number;
  readonly minimumGrowth: number;
  readonly nextGrowth: number | null;
  readonly celebrationId: string | null;
  readonly unlockedItemIds?: readonly string[];
}

export interface Condition {
  readonly conditionId: string;
  readonly label: string;
  readonly metric: string;
  readonly current: number | null;
  readonly target: number;
}

export interface Badge {
  readonly badgeId: string;
  readonly ruleVersionId: string;
  readonly name: string;
  readonly description: string;
  readonly category: BadgeCategory;
  readonly assetId: string | null;
  readonly conditions: readonly Condition[];
  readonly unlockedAt: string | null;
  readonly celebrationId: string | null;
  readonly retired: boolean;
}

export interface RewardData {
  readonly childId: string;
  readonly timezone: string;
  readonly policyStatus: "available" | "unavailable";
  readonly policyVersion: string | null;
  readonly balance: number | null;
  readonly balanceRevision: number;
  readonly ledger: readonly LedgerEntry[];
  readonly level: Level | null;
  readonly badges: readonly Badge[];
  readonly ownedItemIds: readonly string[];
  readonly items: readonly Item[];
  readonly outfit: Outfit;
  readonly companionAssetId: string | null;
  readonly hasUnavailableEquipment: boolean;
  readonly settlementPending: boolean;
  readonly trainingCompletedToday: number;
}

export interface ExchangeInput {
  readonly itemId: string;
  readonly priceVersion: string;
  readonly expectedBalanceRevision: number;
}

export interface ExchangeReceipt {
  readonly exchangeId: string;
  readonly balance: number;
  readonly balanceRevision: number;
  readonly ownedItemId: string;
  readonly itemPrice: number;
  readonly priceVersion: string;
}

export interface OutfitInput {
  readonly slots: Slots;
  readonly expectedRevision: number;
}

export function code(value: unknown): value is string {
  return typeof value === "string" && /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/.test(value);
}

function text(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

export function quantity(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

function nullable<T>(
  value: unknown,
  check: (candidate: unknown) => candidate is T,
): value is T | null {
  return value === null || check(value);
}

function arrayOf<T>(value: unknown, check: (candidate: unknown) => candidate is T): value is T[] {
  return Array.isArray(value) && value.every(check);
}

export function slots(value: unknown): value is Slots {
  return object(value) && Object.entries(value).every(([slot, item]) => code(slot) && code(item));
}

function isPrice(value: unknown): value is Price {
  return (
    object(value) &&
    quantity(value.stars) &&
    value.stars > 0 &&
    text(value.version) &&
    isTimestamp(value.expiresAt)
  );
}

function isItem(value: unknown): value is Item {
  return (
    object(value) &&
    code(value.itemId) &&
    text(value.name) &&
    text(value.category) &&
    Object.hasOwn(outfitCategories, value.category) &&
    code(value.slot) &&
    text(value.slotName) &&
    quantity(value.layer) &&
    arrayOf(value.conflictsWith, code) &&
    nullable(value.assetId, code) &&
    arrayOf(value.shopGroups, text) &&
    value.shopGroups.every((group) => Object.hasOwn(shopGroups, group)) &&
    nullable(value.price, isPrice)
  );
}

export function isOutfit(value: unknown): value is Outfit {
  return object(value) && slots(value.slots) && quantity(value.revision);
}

function isEntry(value: unknown): value is LedgerEntry {
  return (
    object(value) &&
    isUuid(value.entryId) &&
    isUuid(value.sourceEventId) &&
    code(value.ruleVersionId) &&
    (value.kind === "training" || value.kind === "exchange") &&
    Number.isSafeInteger(value.delta) &&
    quantity(value.balanceAfter) &&
    quantity(value.growthDelta) &&
    isTimestamp(value.createdAt)
  );
}

function isLevel(value: unknown): value is Level {
  return (
    object(value) &&
    quantity(value.level) &&
    text(value.name) &&
    quantity(value.growth) &&
    quantity(value.minimumGrowth) &&
    nullable(value.nextGrowth, quantity) &&
    nullable(value.celebrationId, isUuid) &&
    (value.unlockedItemIds === undefined || arrayOf(value.unlockedItemIds, code))
  );
}

function isCondition(value: unknown): value is Condition {
  return (
    object(value) &&
    code(value.conditionId) &&
    text(value.label) &&
    code(value.metric) &&
    nullable(value.current, quantity) &&
    quantity(value.target) &&
    value.target > 0
  );
}

function isBadge(value: unknown): value is Badge {
  return (
    object(value) &&
    code(value.badgeId) &&
    code(value.ruleVersionId) &&
    text(value.name) &&
    text(value.description) &&
    text(value.category) &&
    Object.hasOwn(badgeCategories, value.category) &&
    nullable(value.assetId, code) &&
    arrayOf(value.conditions, isCondition) &&
    nullable(value.unlockedAt, isTimestamp) &&
    nullable(value.celebrationId, isUuid) &&
    typeof value.retired === "boolean"
  );
}

export function isRewardData(value: unknown): value is RewardData {
  return (
    object(value) &&
    isUuid(value.childId) &&
    text(value.timezone) &&
    (value.policyStatus === "available" || value.policyStatus === "unavailable") &&
    nullable(value.policyVersion, code) &&
    nullable(value.balance, quantity) &&
    quantity(value.balanceRevision) &&
    arrayOf(value.ledger, isEntry) &&
    nullable(value.level, isLevel) &&
    arrayOf(value.badges, isBadge) &&
    arrayOf(value.ownedItemIds, code) &&
    arrayOf(value.items, isItem) &&
    isOutfit(value.outfit) &&
    nullable(value.companionAssetId, code) &&
    typeof value.hasUnavailableEquipment === "boolean" &&
    typeof value.settlementPending === "boolean" &&
    quantity(value.trainingCompletedToday)
  );
}

export function isExchangeInput(value: unknown): value is ExchangeInput {
  return (
    object(value) &&
    code(value.itemId) &&
    text(value.priceVersion) &&
    quantity(value.expectedBalanceRevision)
  );
}

export function isExchangeReceipt(value: unknown): value is ExchangeReceipt {
  return (
    object(value) &&
    isUuid(value.exchangeId) &&
    quantity(value.balance) &&
    quantity(value.balanceRevision) &&
    code(value.ownedItemId) &&
    quantity(value.itemPrice) &&
    text(value.priceVersion)
  );
}

export function isCelebration(
  value: unknown,
): value is { celebrationId: string; celebrate: boolean } {
  return object(value) && isUuid(value.celebrationId) && typeof value.celebrate === "boolean";
}

export function sameSlots(a: Slots, b: Slots): boolean {
  const entries = Object.entries(a);
  return (
    entries.length === Object.keys(b).length && entries.every(([slot, item]) => b[slot] === item)
  );
}
