import type { IdentityResponse, Membership } from "../../account/contracts.ts";
import { isUuid } from "../../grants/api/primitives.ts";
import type { Period } from "../../parent-overview/contracts.ts";
import { datesFromSearch, relativeQuery, type DateEntry } from "../../parent-trends/dates.ts";
import { staffOrganizations } from "../children/api.ts";
import type { Groups } from "../overview/contracts.ts";
import type { Dates } from "../overview/date-dialog.ts";

export const trendsPath = "/collaboration/trends";
export type Mode = "4w" | "3m" | "compare";
type SelectionId = string | null | undefined;

export interface Selection {
  readonly orgId: SelectionId;
  readonly groupId: SelectionId;
  readonly dates: DateEntry;
  readonly mode: Mode | null;
}

export function isMode(value: unknown): value is Mode {
  return value === "4w" || value === "3m" || value === "compare";
}

export function memberships(identity: IdentityResponse): readonly Membership[] {
  return staffOrganizations(identity).filter((member) => member.role !== "therapist");
}

export function readSelection(search: string): Selection {
  const query = new URLSearchParams(search);
  const id = (key: "orgId" | "groupId"): SelectionId => {
    const values = query.getAll(key);
    const [value] = values;
    if (values.length === 0) return null;
    return values.length === 1 && isUuid(value) ? value.toLowerCase() : undefined;
  };
  const dates = datesFromSearch(search);
  const modes = query.getAll("view");
  const [mode] = modes;
  return {
    orgId: id("orgId"),
    groupId: id("groupId"),
    dates,
    mode: modes.length === 1 && isMode(mode) ? mode : dates.range?.kind === "7d" ? "4w" : null,
  };
}

export function relativeDates(directory: Groups, mode: "4w" | "3m"): Dates {
  const { today, timezone } = directory;
  if (mode === "3m") {
    const { start, end } = relativeQuery("3m", today, timezone);
    return { start, end };
  }
  const first = new Date(`${today}T00:00:00Z`);
  first.setUTCDate(first.getUTCDate() - 27);
  return { start: first.toISOString().slice(0, 10), end: today };
}

export function selectedPeriod(directory: Groups, { dates, mode }: Selection): Period | null {
  if (dates.range === null) return null;
  const range =
    dates.range.kind === "custom"
      ? dates.range
      : relativeDates(directory, mode === "3m" ? "3m" : "4w");
  return { start: range.start, end: range.end, timezone: directory.timezone };
}

export function scopeQuery(orgId: string, groupId: string | null, dates: Dates): URLSearchParams {
  const query = new URLSearchParams({ orgId, start: dates.start, end: dates.end });
  if (groupId !== null) query.set("groupId", groupId);
  return query;
}
