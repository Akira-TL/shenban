import type { DataOrigin, MemberRole } from "./contracts.ts";

export function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function onlyKeys(value: object, keys: readonly string[]): boolean {
  return Object.keys(value).every((key) => keys.includes(key));
}

export function isUuid(value: unknown): value is string {
  return (
    typeof value === "string" &&
    value.length === 36 &&
    /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value)
  );
}

export function normalizedText(value: string): string {
  return value.trim().normalize("NFC");
}

export function isText(value: unknown): value is string {
  return (
    typeof value === "string" &&
    value.length > 0 &&
    value === normalizedText(value) &&
    !/\p{C}/u.test(value)
  );
}

export function isInputText(value: unknown, maximum?: number): value is string {
  return (
    typeof value === "string" &&
    (maximum === undefined || [...value].length <= maximum) &&
    isText(normalizedText(value))
  );
}

export function isPositiveInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value > 0;
}

export function nullable<T>(
  value: unknown,
  guard: (value: unknown) => value is T,
): value is T | null {
  return value === null || guard(value);
}

export function isList<T>(
  value: unknown,
  guard: (value: unknown) => value is T,
): value is readonly T[] {
  return Array.isArray(value) && value.every((item: unknown) => guard(item));
}

export function unique(values: readonly string[]): boolean {
  return new Set(values).size === values.length;
}

export function sameSet(left: readonly string[], right: readonly string[]): boolean {
  const expected = new Set(right);
  return new Set(left).size === expected.size && left.every((value) => expected.has(value));
}

export function isOrigin(value: unknown): value is DataOrigin {
  return value === "synthetic" || value === "real";
}

export function isRole(value: unknown): value is MemberRole {
  return (
    value === "therapist" ||
    value === "collaborator" ||
    value === "teacher" ||
    value === "algorithm" ||
    value === "annotator" ||
    value === "support" ||
    value === "reviewer" ||
    value === "release_executor" ||
    value === "admin"
  );
}

function timestamp(value: unknown): bigint | null {
  if (typeof value !== "string") return null;
  const parts =
    /^(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,6}))?(Z|[+-]\d{2}:\d{2})$/.exec(value);
  if (!parts || parts[0] !== value) return null;
  const [, date, hour, minute, second, fraction, zone] = parts;
  if (!date || !zone || Number(date.slice(0, 4)) < 1) return null;
  const calendar = new Date(`${date}T00:00:00Z`);
  if (
    !Number.isFinite(calendar.getTime()) ||
    calendar.toISOString().slice(0, 10) !== date ||
    Number(hour) > 23 ||
    Number(minute) > 59 ||
    Number(second) > 59 ||
    (zone !== "Z" && (Number(zone.slice(1, 3)) > 23 || Number(zone.slice(4)) > 59))
  )
    return null;
  const seconds = Date.parse(`${date}T${hour}:${minute}:${second}${zone}`);
  return Number.isFinite(seconds)
    ? BigInt(seconds) * 1000n + BigInt((fraction ?? "").padEnd(6, "0"))
    : null;
}

export function isTimestamp(value: unknown): value is string {
  return timestamp(value) !== null;
}

export function sameInstant(left: string, right: string): boolean {
  const first = timestamp(left);
  return first !== null && first === timestamp(right);
}

export function noLaterThan(left: string, right: string): boolean {
  const first = timestamp(left);
  const second = timestamp(right);
  return first !== null && second !== null && first <= second;
}
