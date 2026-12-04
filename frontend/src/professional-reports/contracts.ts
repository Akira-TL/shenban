export const reportStatuses = ["draft", "in_review", "returned", "approved", "signed"] as const;
export const reportActions = ["edit", "submit", "approve", "return", "sign"] as const;
export const reportScoreLabels = {
  assessmentScore: "评估分数",
  pronunciationClarity: "发音清晰度",
  wordExpression: "词语表达",
  sentenceExpression: "句子表达",
} as const;
const reportScoreMethodLabels = { sum: "求和", mean: "算术平均" } as const;

export type ReportStatus = (typeof reportStatuses)[number];
export type ReportAction = (typeof reportActions)[number];
export type ReviewAction = Extract<ReportAction, "submit" | "approve" | "return">;
type ReportScoreMethod = keyof typeof reportScoreMethodLabels;

interface Period {
  readonly start: string;
  readonly end: string;
}

interface ScoreFields {
  readonly value: number;
  readonly unit: "score";
  readonly sampleCount: number;
  readonly period: Period & { readonly timezone: string };
  readonly calculationVersion: string;
  readonly updatedAt: string;
  readonly numerator: number;
  readonly denominator: number;
}

interface AssessmentScore extends ScoreFields {
  readonly key: "assessmentScore";
}

interface CapabilityScore extends ScoreFields {
  readonly key: Exclude<keyof typeof reportScoreLabels, "assessmentScore">;
  readonly method: ReportScoreMethod;
}

export type ReportScore = AssessmentScore | CapabilityScore;

export interface ReportScoreSource {
  readonly scaleId: string;
  readonly scaleVersionId: string;
  readonly scaleTitle: string;
  readonly version: number;
  readonly reviewRef: string;
  readonly completedAt: string;
  readonly method: ReportScoreMethod;
  readonly numerator: number;
  readonly denominator: number;
  readonly sampleCount: number;
}

export function reportScoreMethodLabel(score: ReportScore, source: ReportScoreSource): string {
  return reportScoreMethodLabels[score.key === "assessmentScore" ? source.method : score.method];
}

export interface ReportScope {
  readonly childId: string;
  readonly orgId: string;
}

export interface ReportVersion extends ReportScope {
  readonly reportId: string;
  readonly reportVersionId: string;
  readonly assessmentId: string;
  readonly version: number;
  readonly revision: number;
  readonly status: ReportStatus;
  readonly conclusion: string | null;
  readonly period: Period & { readonly tz: string };
  readonly scores: readonly [] | readonly [AssessmentScore, ...CapabilityScore[]];
  readonly scoreSource: ReportScoreSource;
  readonly authorId: string | null;
  readonly submittedBy: string | null;
  readonly reviewedBy: string | null;
  readonly reviewedAt: string | null;
  readonly signedBy: string | null;
  readonly signedAt: string | null;
  readonly returnReason: string | null;
  readonly snapshotHash: string | null;
  readonly notificationEventId: string | null;
  readonly updatedAt: string;
  readonly actions: readonly ReportAction[];
}

export interface ReportReadOptions {
  readonly orgId?: string;
  readonly signal: AbortSignal;
  readonly signedOnly?: boolean;
}

export interface ReportListOptions extends ReportReadOptions {
  readonly start?: string;
  readonly end?: string;
  readonly status?: ReportStatus;
  readonly cursor?: string | null;
  readonly limit?: number;
}

export interface ReportVersionOptions extends ReportReadOptions {
  readonly childId?: string;
}

export interface ReportPage {
  readonly reports: readonly ReportVersion[];
  readonly nextCursor: string | null;
}

export interface DraftChanges {
  readonly conclusion: string;
  readonly scoresRef?: string;
}

export interface ReportWrite {
  readonly csrfToken: string;
  readonly operationId: string;
}
