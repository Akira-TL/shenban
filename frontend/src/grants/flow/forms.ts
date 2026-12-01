import type { GrantConfiguration, GrantScope, ConsentPurpose } from "../api/contracts.ts";
import type { RangeDraft } from "../view/contracts.ts";
import { editableDate, expiryFromDate } from "../dates.ts";

export { editableDate, expiryFromDate } from "../dates.ts";

const scopes: readonly GrantScope[] = [
  "report.read",
  "plan.read",
  "plan.write",
  "progress.read",
  "audio.read",
];
const purposes: readonly ConsentPurpose[] = [
  "service",
  "recognition_adaptation",
  "voice_synthesis",
  "model_improvement",
];

export function expiryForDraft(
  date: string,
  base: GrantConfiguration | null,
  timezone: string,
  dateEdited = false,
): string {
  return base !== null && !dateEdited && date === editableDate(base.expiresAt, timezone)
    ? base.expiresAt
    : expiryFromDate(date, timezone);
}

function merge<T extends string>(
  values: readonly T[],
  draft: readonly T[],
  base: readonly T[],
  fresh: readonly T[],
): T[] {
  return values.filter((value) =>
    draft.includes(value) !== base.includes(value) ? draft.includes(value) : fresh.includes(value),
  );
}

export function mergeRangeDraft(
  draft: RangeDraft,
  base: GrantConfiguration,
  fresh: GrantConfiguration,
  timezone: string,
  dateEdited = false,
): RangeDraft {
  const selected = merge(scopes, draft.scopes, base.scopes, fresh.scopes);
  return {
    scopes: selected,
    purposes: merge(purposes, draft.purposes, base.purposes, fresh.purposes),
    expiresDate:
      !dateEdited && draft.expiresDate === editableDate(base.expiresAt, timezone)
        ? editableDate(fresh.expiresAt, timezone)
        : draft.expiresDate,
    confirmPlanWrite: selected.includes("plan.write") && draft.confirmPlanWrite,
  };
}
