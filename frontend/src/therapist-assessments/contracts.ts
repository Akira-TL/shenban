import {
  isPositiveInteger,
  isTimestamp,
  isUuid,
  nullable,
  sameId,
  uniqueIds,
} from "../grants/api/primitives.ts";
import { object } from "../plans/contracts.ts";

export const assessmentTypes = {
  articulation: "构音能力评估",
  expression_social: "表达与社交评估",
  reassessment: "阶段性复评",
};

export const assessmentStatuses = {
  pending: "待开始",
  in_progress: "进行中",
  paused: "已暂停",
  completed: "已完成",
  cancelled: "已取消",
};

export const scaleKinds = { demonstration: "演示量表", professional: "正式量表" };

export type AssessmentType = keyof typeof assessmentTypes;
export type AssessmentStatus = keyof typeof assessmentStatuses;
export type ScaleKind = keyof typeof scaleKinds;
export type TransitionAction = "start" | "pause" | "resume" | "cancel";

export interface Scope {
  readonly orgId: string;
  readonly childId: string;
}

export interface Assessment extends Scope {
  readonly assessmentId: string;
  readonly type: AssessmentType;
  readonly scaleVersionId: string;
  readonly scaleTitle: string;
  readonly scaleKind: ScaleKind;
  readonly reason: string;
  readonly status: AssessmentStatus;
  readonly cursor: string | null;
  readonly revision: number;
  readonly createdBy: string;
  readonly createdAt: string;
  readonly updatedAt: string;
  readonly cancelReason: string | null;
  readonly reportId: string | null;
}

interface ScaleVersion {
  readonly scaleId: string;
  readonly scaleVersionId: string;
  readonly version: number;
  readonly title: string;
  readonly type: AssessmentType;
  readonly kind: ScaleKind;
}

export interface ScaleOption extends ScaleVersion {
  readonly questionCount: number;
}

interface Question {
  readonly questionId: string;
  readonly prompt: string;
  readonly target: string | null;
  readonly required: boolean;
}

interface ScaleSnapshot extends ScaleVersion {
  readonly questions: readonly Question[];
}

export interface AssessmentDetail {
  readonly assessment: Assessment;
  readonly answers: readonly unknown[];
  readonly scaleSnapshot: ScaleSnapshot | null;
  readonly scaleAvailable: boolean;
}

export interface CreateAssessment {
  readonly type: AssessmentType;
  readonly scaleVersionId: string;
  readonly reason: string;
}

export type Transition =
  | { readonly action: "cancel"; readonly reason: string; readonly expectedRevision: number }
  | { readonly action: Exclude<TransitionAction, "cancel">; readonly expectedRevision: number };

export const transitionStatuses = {
  start: "in_progress",
  pause: "paused",
  resume: "in_progress",
  cancel: "cancelled",
} satisfies Record<TransitionAction, AssessmentStatus>;

export function isAssessmentType(value: unknown): value is AssessmentType {
  return typeof value === "string" && Object.hasOwn(assessmentTypes, value);
}

export function isAssessmentStatus(value: unknown): value is AssessmentStatus {
  return typeof value === "string" && Object.hasOwn(assessmentStatuses, value);
}

function isScaleKind(value: unknown): value is ScaleKind {
  return typeof value === "string" && Object.hasOwn(scaleKinds, value);
}

function isText(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

export function isAssessment(value: unknown): value is Assessment {
  return (
    object(value) &&
    isUuid(value.assessmentId) &&
    isUuid(value.orgId) &&
    isUuid(value.childId) &&
    isAssessmentType(value.type) &&
    isUuid(value.scaleVersionId) &&
    isText(value.scaleTitle) &&
    isScaleKind(value.scaleKind) &&
    isText(value.reason) &&
    isAssessmentStatus(value.status) &&
    nullable(value.cursor, isUuid) &&
    isPositiveInteger(value.revision) &&
    isUuid(value.createdBy) &&
    isTimestamp(value.createdAt) &&
    isTimestamp(value.updatedAt) &&
    nullable(value.cancelReason, isText) &&
    nullable(value.reportId, isUuid)
  );
}

function isScaleVersion(value: Record<string, unknown>): value is ScaleVersion & typeof value {
  return (
    isUuid(value.scaleId) &&
    isUuid(value.scaleVersionId) &&
    isPositiveInteger(value.version) &&
    isText(value.title) &&
    isAssessmentType(value.type) &&
    isScaleKind(value.kind)
  );
}

export function isScaleOption(value: unknown): value is ScaleOption {
  return object(value) && isScaleVersion(value) && isPositiveInteger(value.questionCount);
}

function isQuestion(value: unknown): value is Question {
  return (
    object(value) &&
    isUuid(value.questionId) &&
    isText(value.prompt) &&
    nullable(value.target, (target): target is string => typeof target === "string") &&
    typeof value.required === "boolean"
  );
}

function isMatchingSnapshot(value: unknown, assessment: Assessment): value is ScaleSnapshot {
  return (
    object(value) &&
    isScaleVersion(value) &&
    sameId(value.scaleVersionId, assessment.scaleVersionId) &&
    value.type === assessment.type &&
    value.kind === assessment.scaleKind &&
    isListOfQuestions(value.questions)
  );
}

function isListOfQuestions(value: unknown): value is readonly Question[] {
  return (
    Array.isArray(value) &&
    value.length > 0 &&
    value.every(isQuestion) &&
    uniqueIds(value.map((question) => question.questionId))
  );
}

export function isAssessmentDetail(value: unknown): value is AssessmentDetail {
  return (
    object(value) &&
    isAssessment(value.assessment) &&
    Array.isArray(value.answers) &&
    typeof value.scaleAvailable === "boolean" &&
    (value.scaleSnapshot === null
      ? !value.scaleAvailable
      : isMatchingSnapshot(value.scaleSnapshot, value.assessment))
  );
}
