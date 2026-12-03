import { isCount, isText, isTimestamp, isUuid, listOf, object, optional } from "./shared.ts";

export const splits = { train: "训练集", validation: "验证集", test: "测试集" };
export const states = {
  draft: "草稿",
  in_review: "待审核",
  approved: "已审核",
  frozen: "已冻结",
  blocked: "已阻断",
};
export type Split = keyof typeof splits;
export type DatasetStatus = keyof typeof states;

export interface Isolation {
  readonly isolationReportId: string;
  readonly datasetVersionId: string;
  readonly manifestHash: string;
  readonly split: Split;
  readonly passed: boolean;
  readonly checkedAt: string;
  readonly approvedRevision?: number | null;
}

export interface Dataset {
  readonly datasetId: string;
  readonly datasetVersionId: string;
  readonly projectId: string;
  readonly name: string;
  readonly split: Split;
  readonly revision: number;
  readonly status: DatasetStatus;
  readonly availability: "available" | "blocked" | "unknown";
  readonly availabilityReason: string | null;
  readonly sampleCount: number;
  readonly sampleIds: readonly string[] | null;
  readonly manifestHash: string;
  readonly consentSnapshotId: string;
  readonly isolationReport: Isolation | null;
  readonly derivedFromVersionId: string | null;
  readonly approvedAt: string | null;
  readonly frozenAt: string | null;
  readonly validUntil: string;
  readonly createdAt: string;
  readonly updatedAt: string;
}

export interface Candidate {
  readonly sampleId: string;
  readonly annotationRevision: number;
  readonly approvedAt: string;
  readonly validUntil: string;
}

export interface ConsentSnapshot {
  readonly consentSnapshotId: string;
  readonly projectId: string;
  readonly manifestHash: string;
  readonly sampleCount: number;
  readonly createdAt: string;
  readonly validUntil: string;
}

export function digest(value: unknown): value is string {
  return typeof value === "string" && /^[a-f0-9]{64}$/.test(value);
}

export function isSplit(value: unknown): value is Split {
  return typeof value === "string" && Object.hasOwn(splits, value);
}

export function isIsolation(value: unknown): value is Isolation {
  return (
    object(value) &&
    isUuid(value.isolationReportId) &&
    isUuid(value.datasetVersionId) &&
    digest(value.manifestHash) &&
    isSplit(value.split) &&
    typeof value.passed === "boolean" &&
    isTimestamp(value.checkedAt) &&
    (value.approvedRevision === undefined ||
      value.approvedRevision === null ||
      (isCount(value.approvedRevision) && value.approvedRevision > 0))
  );
}

export function isDataset(value: unknown): value is Dataset {
  return (
    object(value) &&
    isUuid(value.datasetId) &&
    isUuid(value.datasetVersionId) &&
    isUuid(value.projectId) &&
    isText(value.name) &&
    isSplit(value.split) &&
    isCount(value.revision) &&
    typeof value.status === "string" &&
    Object.hasOwn(states, value.status) &&
    (value.availability === "available" ||
      value.availability === "blocked" ||
      value.availability === "unknown") &&
    optional(value.availabilityReason, isText) &&
    isCount(value.sampleCount) &&
    (value.sampleIds === null || listOf(value.sampleIds, isUuid)) &&
    digest(value.manifestHash) &&
    isUuid(value.consentSnapshotId) &&
    optional(value.isolationReport, isIsolation) &&
    optional(value.derivedFromVersionId, isUuid) &&
    optional(value.approvedAt, isTimestamp) &&
    optional(value.frozenAt, isTimestamp) &&
    isTimestamp(value.validUntil) &&
    isTimestamp(value.createdAt) &&
    isTimestamp(value.updatedAt)
  );
}

export function isCandidate(value: unknown): value is Candidate {
  return (
    object(value) &&
    isUuid(value.sampleId) &&
    isCount(value.annotationRevision) &&
    isTimestamp(value.approvedAt) &&
    isTimestamp(value.validUntil)
  );
}

export function isSnapshot(value: unknown): value is ConsentSnapshot {
  return (
    object(value) &&
    isUuid(value.consentSnapshotId) &&
    isUuid(value.projectId) &&
    digest(value.manifestHash) &&
    isCount(value.sampleCount) &&
    isTimestamp(value.createdAt) &&
    isTimestamp(value.validUntil)
  );
}

export function availabilityLabel(dataset: Dataset): string {
  switch (dataset.availabilityReason) {
    case "CONSENT_CHANGED":
      return "用途同意已变更";
    case "GRANT_CHANGED":
      return "逐样本授权已变更";
    case "SOURCE_ERASED":
      return "源资料已进入处置";
    case "PURPOSE_BLOCKED":
      return "项目已阻断用途";
    case "EVIDENCE_CHANGED":
      return "证据已变化或到期";
  }
  if (dataset.availability === "available") return "有效";
  return dataset.availability === "unknown" ? "待核对" : "已阻断";
}
