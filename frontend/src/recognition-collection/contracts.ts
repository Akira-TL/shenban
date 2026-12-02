import {
  isList,
  isObject,
  isOrigin,
  isPositiveInteger,
  isTimestamp,
  isUuid,
} from "../member-invitations/primitives.ts";
import { uniqueIds } from "../grants/api/primitives.ts";

export const categories = ["syllable", "word", "sentence"] as const;
export type Category = (typeof categories)[number];

export interface CollectionItem {
  readonly itemId: string;
  readonly category: Category;
  readonly contentVersionId: string;
  readonly text: string;
  readonly audioAssetId: string;
}

export interface CollectionPlanVersion {
  readonly collectionPlanVersionId: string;
  readonly title: string;
  readonly version: number;
  readonly locale: string;
  readonly ageRange: { readonly minYears: number; readonly maxYears: number };
  readonly estimatedMinutes: { readonly min: number; readonly max: number };
  readonly items: readonly CollectionItem[];
  readonly dataOrigin: "real" | "synthetic";
  readonly deviceNotes: string;
  readonly publishedAt: string;
}

export interface CollectionDirectory {
  readonly childId: string;
  readonly kind: "recognition";
  readonly consentId: string | null;
  readonly plans: readonly CollectionPlanVersion[];
}

export interface CollectionView {
  readonly collectionId: string;
  readonly childId: string;
  readonly kind: "recognition";
  readonly collectionPlanVersionId: string;
  readonly consentId: string;
  readonly status: "draft" | "discarded";
  readonly confirmedItemIds: readonly string[];
  readonly revision: number;
  readonly createdAt: string;
  readonly updatedAt: string;
  readonly createdBy: string;
}

export type CollectionMutation =
  | {
      readonly action: "create";
      readonly key: string;
      readonly planId: string;
      readonly consentId: string;
    }
  | { readonly action: "discard"; readonly key: string; readonly draft: CollectionView };

function text(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

function age(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

function isCategory(value: unknown): value is Category {
  return categories.some((item) => item === value);
}

function isItem(value: unknown): value is CollectionItem {
  return (
    isObject(value) &&
    "itemId" in value &&
    isUuid(value.itemId) &&
    "category" in value &&
    isCategory(value.category) &&
    "contentVersionId" in value &&
    isUuid(value.contentVersionId) &&
    "text" in value &&
    text(value.text) &&
    "audioAssetId" in value &&
    isUuid(value.audioAssetId)
  );
}

function isAgeRange(value: unknown): value is CollectionPlanVersion["ageRange"] {
  return (
    isObject(value) &&
    "minYears" in value &&
    age(value.minYears) &&
    "maxYears" in value &&
    age(value.maxYears) &&
    value.maxYears >= value.minYears
  );
}

function isMinutes(value: unknown): value is CollectionPlanVersion["estimatedMinutes"] {
  return (
    isObject(value) &&
    "min" in value &&
    isPositiveInteger(value.min) &&
    "max" in value &&
    isPositiveInteger(value.max) &&
    value.max >= value.min
  );
}

export function isPlan(value: unknown): value is CollectionPlanVersion {
  return (
    isObject(value) &&
    "collectionPlanVersionId" in value &&
    isUuid(value.collectionPlanVersionId) &&
    "title" in value &&
    text(value.title) &&
    "version" in value &&
    isPositiveInteger(value.version) &&
    "locale" in value &&
    text(value.locale) &&
    "ageRange" in value &&
    isAgeRange(value.ageRange) &&
    "estimatedMinutes" in value &&
    isMinutes(value.estimatedMinutes) &&
    "items" in value &&
    isList(value.items, isItem) &&
    uniqueIds(value.items.map((item) => item.itemId)) &&
    "dataOrigin" in value &&
    isOrigin(value.dataOrigin) &&
    "deviceNotes" in value &&
    text(value.deviceNotes) &&
    "publishedAt" in value &&
    isTimestamp(value.publishedAt)
  );
}

export function isDirectory(value: unknown): value is CollectionDirectory {
  return (
    isObject(value) &&
    "childId" in value &&
    isUuid(value.childId) &&
    "kind" in value &&
    value.kind === "recognition" &&
    "consentId" in value &&
    (value.consentId === null || isUuid(value.consentId)) &&
    "plans" in value &&
    isList(value.plans, isPlan) &&
    uniqueIds(value.plans.map((plan) => plan.collectionPlanVersionId))
  );
}

export function isCollection(value: unknown): value is CollectionView {
  return (
    isObject(value) &&
    "collectionId" in value &&
    isUuid(value.collectionId) &&
    "childId" in value &&
    isUuid(value.childId) &&
    "kind" in value &&
    value.kind === "recognition" &&
    "collectionPlanVersionId" in value &&
    isUuid(value.collectionPlanVersionId) &&
    "consentId" in value &&
    isUuid(value.consentId) &&
    "status" in value &&
    (value.status === "draft" || value.status === "discarded") &&
    "confirmedItemIds" in value &&
    isList(value.confirmedItemIds, isUuid) &&
    uniqueIds(value.confirmedItemIds) &&
    "revision" in value &&
    isPositiveInteger(value.revision) &&
    "createdAt" in value &&
    isTimestamp(value.createdAt) &&
    "updatedAt" in value &&
    isTimestamp(value.updatedAt) &&
    "createdBy" in value &&
    isUuid(value.createdBy)
  );
}
