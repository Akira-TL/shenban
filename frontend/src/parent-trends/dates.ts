import { periodFor, type Period } from "../parent-overview/contracts.ts";
import { isDay } from "../plans/contracts.ts";

const dayMs = 86_400_000;

export type Granularity = "day" | "week" | "month";
export type Preset = "7d" | "30d" | "3m";

export interface CustomRange {
  readonly kind: "custom";
  readonly start: string;
  readonly end: string;
}

export type Range = { readonly kind: Preset } | CustomRange;

export interface DateIssue {
  readonly message: string;
  readonly field: "start" | "end" | "both";
}

export type DateEntry =
  | { readonly range: Range; readonly issue?: undefined }
  | {
      readonly range: null;
      readonly issue: DateIssue;
      readonly start: string;
      readonly end: string;
    };

export interface TrendQuery {
  readonly start: string;
  readonly end: string;
  readonly granularity: Granularity;
}

function dateAt(day: string): Date {
  return new Date(`${day}T00:00:00Z`);
}

export function isCalendarDay(value: unknown): value is string {
  return isDay(value) && !value.startsWith("0000-");
}

export function daysInRange(start: string, end: string): number {
  return (dateAt(end).getTime() - dateAt(start).getTime()) / dayMs + 1;
}

function shiftDay(day: string, amount: number): string {
  const date = dateAt(day);
  date.setUTCDate(date.getUTCDate() + amount);
  return date.toISOString().slice(0, 10);
}

export function previousPeriod(period: Period): Period | null {
  const start = shiftDay(period.start, -daysInRange(period.start, period.end));
  return isCalendarDay(start)
    ? { start, end: shiftDay(period.start, -1), timezone: period.timezone }
    : null;
}

export function validateDates(start: string, end: string): DateIssue | null {
  if (!isCalendarDay(start)) return { field: "start", message: "请输入有效的开始日期。" };
  if (!isCalendarDay(end)) return { field: "end", message: "请输入有效的结束日期。" };
  if (end < start) return { field: "end", message: "结束日期不得早于开始日期。" };
  return null;
}

export function datesFromSearch(search: string): DateEntry {
  const parameters = new URLSearchParams(search);
  const starts = parameters.getAll("start");
  const ends = parameters.getAll("end");
  if (!starts.length && !ends.length) return { range: { kind: "7d" } };

  const start = starts[0] ?? "";
  const end = ends[0] ?? "";
  const issue =
    starts.length > 1 || ends.length > 1
      ? ({ field: "both", message: "链接中的起止日期必须各提供一次，请核对后查询。" } as const)
      : validateDates(start, end);
  return issue ? { range: null, issue, start, end } : { range: { kind: "custom", start, end } };
}

export function customQuery({ start, end }: CustomRange): TrendQuery {
  const days = daysInRange(start, end);
  const granularity = days <= 14 ? "day" : days <= 90 ? "week" : "month";
  return { start, end, granularity };
}

export function relativeQuery(kind: "30d" | "3m", today: string, timezone: string): TrendQuery {
  if (kind === "30d") {
    const { start, end } = periodFor(30, today, timezone);
    return { start, end, granularity: "week" };
  }

  const start = dateAt(today);
  const day = start.getUTCDate();
  start.setUTCMonth(start.getUTCMonth() - 3, 1);
  const last = new Date(start);
  last.setUTCMonth(last.getUTCMonth() + 1, 0);
  start.setUTCDate(Math.min(day, last.getUTCDate()) + 1);
  return { start: start.toISOString().slice(0, 10), end: today, granularity: "month" };
}
