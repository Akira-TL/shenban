import { roleNames } from "../../account/contracts.ts";
import { isConsentPurpose } from "../../consents/guards.ts";
import {
  isList,
  isObject,
  isOrigin,
  isPositiveInteger,
  isText,
  isTimestamp,
  isUuid,
  noLaterThan,
  nullable,
  onlyKeys,
  sameInstant,
  sameSet,
  unique,
} from "../../member-invitations/primitives.ts";
import type { GrantScope, Role, SubjectType } from "./contracts.ts";

export {
  isConsentPurpose,
  isList,
  isObject,
  isOrigin,
  isPositiveInteger,
  isText,
  isTimestamp,
  isUuid,
  noLaterThan,
  nullable,
  onlyKeys,
  sameInstant,
  sameSet,
  unique,
};

export function isSubjectType(value: unknown): value is SubjectType {
  return value === "person" || value === "organization";
}

export function isGrantScope(value: unknown): value is GrantScope {
  return (
    value === "report.read" ||
    value === "plan.read" ||
    value === "plan.write" ||
    value === "progress.read" ||
    value === "audio.read"
  );
}

export function isRole(value: unknown): value is Role {
  return typeof value === "string" && Object.hasOwn(roleNames, value);
}

export function isRevision(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

export function isCursor(value: unknown): value is string {
  return isText(value) && value.length <= 2048;
}

export function subset<T>(left: readonly T[], right: readonly T[]): boolean {
  return left.every((value) => right.includes(value));
}

export function sameId(left: string, right: string): boolean {
  return left.toLowerCase() === right.toLowerCase();
}

export function uniqueIds(values: readonly string[]): boolean {
  return unique(values.map((value) => value.toLowerCase()));
}
