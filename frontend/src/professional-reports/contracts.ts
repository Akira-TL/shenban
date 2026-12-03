export const reportStatuses = ["draft", "in_review", "returned", "approved", "signed"] as const;
export const reportActions = ["edit", "submit", "approve", "return", "sign"] as const;

export type ReportStatus = (typeof reportStatuses)[number];
export type ReportAction = (typeof reportActions)[number];
export type ReviewAction = Extract<ReportAction, "submit" | "approve" | "return">;

interface Period {
  readonly start: string;
  readonly end: string;
}

export interface ReportScore {
  readonly key: "assessmentScore";
  readonly value: number;
  readonly unit: "score";
  readonly sampleCount: number;
  readonly period: Period & { readonly timezone: string };
  readonly calculationVersion: string;
  readonly updatedAt: string;
  readonly numerator: number;
  readonly denominator: number;
}

export interface ReportScoreSource {
  readonly scaleId: string;
  readonly scaleVersionId: string;
  readonly scaleTitle: string;
  readonly version: number;
  readonly reviewRef: string;
  readonly completedAt: string;
  readonly method: "sum" | "mean";
  readonly numerator: number;
  readonly denominator: number;
  readonly sampleCount: number;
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
  readonly scores: readonly ReportScore[];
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
