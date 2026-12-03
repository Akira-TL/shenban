import type { Period } from "../parent-overview/contracts.ts";
import { isCalendarDay } from "../parent-trends/dates.ts";

export const weeks = { current: "本周", previous: "上周" } as const;
export type Week = keyof typeof weeks;

export interface ObservationInput {
  readonly date: string;
  readonly text: string;
}

export interface FamilyObservation extends ObservationInput {
  readonly observationId: string;
  readonly childId: string;
  readonly authorId: string;
  readonly revision: number;
}

export interface ObservationPage {
  readonly records: readonly FamilyObservation[];
  readonly today: string;
  readonly period: Period;
  readonly nextCursor: string | null;
}

export interface ObservationTarget {
  readonly observationId: string;
  readonly expectedRevision: number;
}

export interface ObservationWrite {
  readonly key: string;
  readonly input: ObservationInput;
  readonly target: ObservationTarget | null;
}

export interface FieldIssues {
  readonly date?: string;
  readonly text?: string;
}

export function selectedWeek(search: string): Week {
  const values = new URLSearchParams(search).getAll("week");
  return values.length === 1 && values[0] === "previous" ? "previous" : "current";
}

export function reportsPath(childId: string | null, week: Week): string {
  const query = new URLSearchParams(childId ? { childId, week } : { week });
  return `/parent/reports?${query}`;
}

export function inPeriod(date: string, period: Period): boolean {
  return date >= period.start && date <= period.end;
}

export const textLimit = 2_000;
const edgeWhitespace = /^[\p{White_Space}\u001c-\u001f]+|[\p{White_Space}\u001c-\u001f]+$/gu;
const invalidCharacters = /[\u0000\uD800-\uDFFF]/u;

export function normalizeObservation(text: string): string {
  return text.replace(edgeWhitespace, "").normalize("NFC");
}

export function observationLength(text: string): number {
  return [...normalizeObservation(text)].length;
}

export function checkObservation(input: ObservationInput, today: string): FieldIssues {
  const date = !isCalendarDay(input.date)
    ? "请选择有效的记录日期。"
    : input.date > today
      ? `记录日期不能晚于家庭今天（${today}）。`
      : undefined;
  const length = observationLength(input.text);
  const text = !length
    ? "请输入观察内容。"
    : length > textLimit
      ? `观察内容最多 ${textLimit} 个字符。`
      : invalidCharacters.test(input.text)
        ? "观察内容含有无效字符，请修改后保存。"
        : undefined;
  return { date, text };
}

export function prepareObservation(
  input: ObservationInput,
  target: ObservationTarget | null,
  previous: ObservationWrite | null,
): ObservationWrite {
  const text = normalizeObservation(input.text);
  if (
    previous &&
    previous.input.date === input.date &&
    previous.input.text === text &&
    previous.target?.observationId === target?.observationId &&
    previous.target?.expectedRevision === target?.expectedRevision
  ) {
    return previous;
  }
  return { key: crypto.randomUUID(), input: { date: input.date, text }, target };
}
