import { isRevision, isTimestamp, isUuid } from "../grants/api/primitives.ts";

export type PlanSource = "guardian" | "therapist" | "batch";
export type PlanMode = "guardian" | "therapist";
export type PlanStatus =
  "draft" | "published" | "active" | "superseded" | "withdrawing" | "withdrawn";
export type TrainingResource = "phoneme" | "word" | "sentence" | "scenario" | "book";

export interface ChildSummary {
  readonly childId: string;
  readonly nickname: string;
  readonly ageYears: number | null;
  readonly scopes?: readonly string[];
}

export interface PlanContext {
  readonly childId: string;
  readonly nickname: string;
  readonly timezone: string;
  readonly today: string;
  readonly canEdit: boolean;
  readonly source: PlanMode | null;
}

export interface TaskInput {
  readonly planTaskId?: string;
  readonly name: string;
  readonly contentVersionId: string;
  readonly weekdayMask: number;
  readonly days: number;
  readonly minutesPerDay: number;
  readonly completionPolicyId?: string;
}

export interface PlanTask extends TaskInput {
  readonly planTaskId: string;
  readonly completionPolicyId: string;
}

export interface PlanInput {
  readonly goal: string;
  readonly startDate: string;
  readonly endDate: string;
  readonly timezone: string;
  readonly tasks: readonly TaskInput[];
}

export interface Plan extends PlanInput {
  readonly planId: string;
  readonly planVersionId: string;
  readonly childId: string;
  readonly version: number;
  readonly revision: number;
  readonly source: PlanSource;
  readonly authorId: string;
  readonly derivedFrom: string | null;
  readonly status: PlanStatus;
  readonly tasks: readonly PlanTask[];
  readonly weeklyMinutes: number;
  readonly deliveryId?: string | null;
  readonly withdrawalId: string | null;
}

type PlanPayload = Omit<Plan, "withdrawalId"> & { readonly withdrawalId?: string | null };

export interface ResourceChoice {
  readonly versionId: string;
  readonly version: number;
  readonly title: string;
  readonly type: TrainingResource;
  readonly available: boolean;
  readonly ageRange: { readonly minYears: number; readonly maxYears: number };
  readonly completionPolicy: { readonly completionPolicyId: string } | null;
}

export interface PageMeta {
  readonly nextCursor: string | null;
  readonly hasMore: boolean;
}

export interface Scope {
  readonly childId: string;
  readonly organizationId: string | null;
}

export interface PlanPage {
  readonly plans: readonly Plan[];
  readonly context: PlanContext;
}

export interface PendingSave extends Scope {
  readonly planId: string | null;
  readonly operationId: string;
  readonly body: PlanInput & { readonly derivedFrom?: string; readonly expectedRevision?: number };
}

export const weekdays = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"] as const;

export const resourceNames = {
  phoneme: "发音练习",
  word: "词语练习",
  sentence: "句子练习",
  scenario: "情景对话",
  book: "绘本跟读",
} as const;

const planStatuses: ReadonlySet<unknown> = new Set<PlanStatus>([
  "draft",
  "published",
  "active",
  "superseded",
  "withdrawing",
  "withdrawn",
]);

export function occupiedDays(mask: number): number {
  return weekdays.filter((_, index) => (mask & (1 << index)) !== 0).length;
}

export function plannedMinutes(tasks: readonly TaskInput[]): number {
  return tasks.reduce((sum, task) => sum + task.days * task.minutesPerDay, 0);
}

export function object(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function nonempty(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

function integer(value: unknown, minimum: number): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= minimum;
}

export function isDay(value: unknown): value is string {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const parsed = Date.parse(`${value}T00:00:00Z`);
  return Number.isFinite(parsed) && new Date(parsed).toISOString().slice(0, 10) === value;
}

export function isChildSummary(value: unknown): value is ChildSummary {
  return (
    object(value) &&
    isUuid(value.childId) &&
    nonempty(value.nickname) &&
    (value.ageYears === null || integer(value.ageYears, 0)) &&
    (value.scopes === undefined || (Array.isArray(value.scopes) && value.scopes.every(nonempty)))
  );
}

export function isContext(value: unknown): value is PlanContext {
  return (
    object(value) &&
    isUuid(value.childId) &&
    nonempty(value.nickname) &&
    nonempty(value.timezone) &&
    isDay(value.today) &&
    typeof value.canEdit === "boolean" &&
    (value.source === null || value.source === "guardian" || value.source === "therapist") &&
    (!value.canEdit || value.source !== null)
  );
}

export function isTask(value: unknown): value is PlanTask {
  return (
    object(value) &&
    isUuid(value.planTaskId) &&
    isUuid(value.contentVersionId) &&
    isUuid(value.completionPolicyId) &&
    nonempty(value.name) &&
    integer(value.weekdayMask, 1) &&
    value.weekdayMask <= 127 &&
    value.days === occupiedDays(value.weekdayMask) &&
    integer(value.minutesPerDay, 1) &&
    value.minutesPerDay <= 60
  );
}

function tasks(value: unknown): value is readonly PlanTask[] {
  return (
    Array.isArray(value) &&
    value.every(isTask) &&
    value.length === new Set(value.map((task) => task.planTaskId)).size
  );
}

export function isPlan(value: unknown): value is PlanPayload {
  return (
    object(value) &&
    isUuid(value.planId) &&
    isUuid(value.planVersionId) &&
    isUuid(value.childId) &&
    isUuid(value.authorId) &&
    (value.derivedFrom === null || isUuid(value.derivedFrom)) &&
    integer(value.version, 0) &&
    isRevision(value.revision) &&
    planStatuses.has(value.status) &&
    (value.source === "guardian" || value.source === "therapist" || value.source === "batch") &&
    nonempty(value.goal) &&
    nonempty(value.timezone) &&
    isDay(value.startDate) &&
    isDay(value.endDate) &&
    value.startDate <= value.endDate &&
    tasks(value.tasks) &&
    value.weeklyMinutes === plannedMinutes(value.tasks) &&
    (value.deliveryId === undefined || value.deliveryId === null || isUuid(value.deliveryId)) &&
    (value.withdrawalId === undefined || value.withdrawalId === null || isUuid(value.withdrawalId))
  );
}

export function isResource(value: unknown): value is ResourceChoice {
  return (
    object(value) &&
    isUuid(value.versionId) &&
    integer(value.version, 1) &&
    nonempty(value.title) &&
    typeof value.type === "string" &&
    Object.hasOwn(resourceNames, value.type) &&
    typeof value.available === "boolean" &&
    object(value.ageRange) &&
    integer(value.ageRange.minYears, 0) &&
    integer(value.ageRange.maxYears, value.ageRange.minYears) &&
    (value.completionPolicy === null ||
      (object(value.completionPolicy) && isUuid(value.completionPolicy.completionPolicyId)))
  );
}

export function isPageMeta(value: unknown): value is PageMeta {
  return (
    object(value) &&
    isUuid(value.requestId) &&
    isTimestamp(value.serverTime) &&
    (value.nextCursor === null || nonempty(value.nextCursor)) &&
    typeof value.hasMore === "boolean" &&
    value.hasMore === (value.nextCursor !== null)
  );
}
