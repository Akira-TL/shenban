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

export interface Question {
  readonly questionId: string;
  readonly prompt: string;
  readonly target: string | null;
  readonly required: boolean;
}

interface ScaleSnapshot extends ScaleVersion {
  readonly questions: readonly Question[];
}

export interface AssessmentAnswer {
  readonly assessmentId: string;
  readonly questionId: string;
  readonly score: number | null;
  readonly observation: string;
  readonly recordingId: string | null;
  readonly revision: number;
}

export interface AssessmentScoring {
  readonly minScore: number;
  readonly maxScore: number;
  readonly instructions: string;
}

export interface AssessmentDetail {
  readonly assessment: Assessment;
  readonly answers: readonly AssessmentAnswer[];
  readonly scaleSnapshot: ScaleSnapshot | null;
  readonly scaleAvailable: boolean;
  readonly scoring: AssessmentScoring | null;
}

export interface AnswerFields {
  readonly observation?: string;
  readonly score?: number | null;
  readonly recordingId?: string | null;
}

export interface AnswerInput extends AnswerFields {
  readonly expectedRevision: number;
  readonly advance?: boolean;
}

export interface AnswerSaved {
  readonly answer: AssessmentAnswer | null;
  readonly cursor: string | null;
  readonly assessmentRevision: number;
}

export interface AssessmentCompleted {
  readonly assessmentStatus: "completed";
  readonly reportDraftId: string | null;
  readonly assessmentRevision: number;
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

function isInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value);
}

export function sameNullableId(left: string | null, right: string | null): boolean {
  return left === null || right === null ? left === right : sameId(left, right);
}

export function isAssessmentAnswer(value: unknown): value is AssessmentAnswer {
  return (
    object(value) &&
    isUuid(value.assessmentId) &&
    isUuid(value.questionId) &&
    nullable(value.score, isInteger) &&
    typeof value.observation === "string" &&
    nullable(value.recordingId, isUuid) &&
    isPositiveInteger(value.revision)
  );
}

function isScoring(value: unknown): value is AssessmentScoring {
  return (
    object(value) &&
    isInteger(value.minScore) &&
    isInteger(value.maxScore) &&
    value.minScore <= value.maxScore &&
    isText(value.instructions)
  );
}

type DetailPayload = Omit<AssessmentDetail, "scoring"> & Partial<Pick<AssessmentDetail, "scoring">>;

export function isAssessmentDetail(value: unknown): value is DetailPayload {
  if (
    !object(value) ||
    !isAssessment(value.assessment) ||
    typeof value.scaleAvailable !== "boolean"
  )
    return false;
  const { assessment, answers, scaleSnapshot, scaleAvailable, scoring } = value;
  if (
    scoring != null &&
    (!scaleAvailable || assessment.scaleKind !== "professional" || !isScoring(scoring))
  )
    return false;
  if (
    !Array.isArray(answers) ||
    !answers.every(isAssessmentAnswer) ||
    !uniqueIds(answers.map((answer) => answer.questionId)) ||
    !answers.every((answer) => sameId(answer.assessmentId, assessment.assessmentId))
  )
    return false;
  if (scaleSnapshot === null) return !scaleAvailable;
  if (!isMatchingSnapshot(scaleSnapshot, assessment)) return false;
  const questions = new Set(
    scaleSnapshot.questions.map((question) => question.questionId.toLowerCase()),
  );
  return (
    (assessment.cursor === null || questions.has(assessment.cursor.toLowerCase())) &&
    answers.every((answer) => questions.has(answer.questionId.toLowerCase()))
  );
}

export function isAnswerSaved(value: unknown): value is AnswerSaved {
  return (
    object(value) &&
    nullable(value.answer, isAssessmentAnswer) &&
    nullable(value.cursor, isUuid) &&
    isPositiveInteger(value.assessmentRevision)
  );
}

export function isAssessmentCompleted(value: unknown): value is AssessmentCompleted {
  return (
    object(value) &&
    value.assessmentStatus === "completed" &&
    nullable(value.reportDraftId, isUuid) &&
    isPositiveInteger(value.assessmentRevision)
  );
}
