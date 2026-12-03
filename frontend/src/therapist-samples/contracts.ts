import {
  isObject,
  isPositiveInteger,
  isTimestamp,
  isUuid,
  nullable,
  sameId,
} from "../grants/api/primitives.ts";

export const annotationTypes = {
  substitution: "替换",
  omission: "遗漏",
  addition: "添加",
  other: "其他",
} as const;

export const annotationStatuses = {
  draft: "草稿",
  submitted: "待复核",
  approved: "已入标注库",
  returned: "已退回",
} as const;

export const sources = {
  collection: "识别适配采集",
  expression: "表达录音",
  assessment: "评估录音",
} as const;

export type AnnotationType = keyof typeof annotationTypes;
export type AnnotationStatus = keyof typeof annotationStatuses;
export type Purpose = "service" | "recognition_adaptation";

export interface SampleSummary {
  readonly sampleId: string;
  readonly childId: string;
  readonly source: keyof typeof sources;
  readonly dataOrigin: "synthetic" | "real";
  readonly collectionId: string | null;
  readonly assessmentId: string | null;
  readonly itemId: string | null;
  readonly attemptId: string | null;
  readonly createdAt: string;
  readonly annotationStatus: AnnotationStatus | null;
}

export interface Sample extends SampleSummary {
  readonly recordingId: string;
  readonly purpose: Purpose;
  readonly confirmed: boolean | null;
  readonly qualityStatus: "quality_pending" | "quality_failed" | "accepted" | "rejected" | null;
}

export interface Segment {
  readonly startMs: number;
  readonly endMs: number;
  readonly phoneme: string;
}

export interface Inference {
  readonly inferenceId: string;
  readonly sessionId: string | null;
  readonly modelVersionId: string;
  readonly modelKind: "general" | "personal" | "unknown";
  readonly rawText: string;
  readonly confidence: number | null;
  readonly segments: readonly Segment[];
  readonly createdAt: string;
}

export interface Annotation {
  readonly annotationId: string;
  readonly revision: number;
  readonly childId: string;
  readonly sampleId: string;
  readonly orgId: string;
  readonly inferenceId: string | null;
  readonly confirmedText: string;
  readonly types: readonly AnnotationType[];
  readonly note: string | null;
  readonly status: AnnotationStatus;
  readonly authorId: string;
  readonly reviewerId: string | null;
  readonly reviewReason: string | null;
  readonly createdAt: string;
  readonly reviewedAt: string | null;
  readonly approvalEventId?: string | null;
}

export interface AvailableMedia {
  readonly status: "available";
  readonly mediaPath: string;
  readonly metadataPath: string;
  readonly durationMs: number;
}

export type MediaAccess =
  | AvailableMedia
  | {
      readonly status: "forbidden" | "missing" | "expired" | "unavailable";
      readonly mediaPath: null;
      readonly metadataPath: null;
      readonly durationMs: null;
    };

export interface Detail {
  readonly sample: Sample;
  readonly orgId: string;
  readonly inferences: readonly Inference[];
  readonly inferenceStatus: "ready" | "pending" | "unavailable";
  readonly annotations: readonly Annotation[];
  readonly mediaAccess: MediaAccess;
  readonly currentRevision: number | null;
  readonly canEdit: boolean;
  readonly canReview: boolean;
}

export interface SaveBody {
  readonly action: "save" | "submit";
  readonly expectedRevision: number | null;
  readonly confirmedText: string;
  readonly types: readonly AnnotationType[];
  readonly note: string | null;
  readonly inferenceId: string | null;
}

export interface ReviewBody {
  readonly decision: "approve" | "return";
  readonly revision: number;
  readonly reason: string | null;
}

export type Operation =
  | {
      readonly kind: "save";
      readonly id: string;
      readonly sampleId: string;
      readonly body: SaveBody;
    }
  | {
      readonly kind: "review";
      readonly id: string;
      readonly annotationId: string;
      readonly body: ReviewBody;
    };

function string(value: unknown): value is string {
  return typeof value === "string";
}

function member<T extends object>(items: T, value: unknown): value is Extract<keyof T, string> {
  return typeof value === "string" && Object.hasOwn(items, value);
}

export function isSummary(value: unknown): value is SampleSummary {
  return (
    isObject(value) &&
    isUuid(value.sampleId) &&
    isUuid(value.childId) &&
    member(sources, value.source) &&
    (value.dataOrigin === "real" || value.dataOrigin === "synthetic") &&
    nullable(value.collectionId, isUuid) &&
    nullable(value.assessmentId, isUuid) &&
    nullable(value.itemId, isUuid) &&
    nullable(value.attemptId, isUuid) &&
    isTimestamp(value.createdAt) &&
    (value.annotationStatus === null || member(annotationStatuses, value.annotationStatus))
  );
}

function isSample(value: unknown): value is Sample {
  return (
    isObject(value) &&
    isUuid(value.recordingId) &&
    (value.purpose === "service" || value.purpose === "recognition_adaptation") &&
    (value.confirmed === null || typeof value.confirmed === "boolean") &&
    (value.qualityStatus === null ||
      value.qualityStatus === "quality_pending" ||
      value.qualityStatus === "quality_failed" ||
      value.qualityStatus === "accepted" ||
      value.qualityStatus === "rejected") &&
    isSummary(value)
  );
}

function isSegment(value: unknown): value is Segment {
  return (
    isObject(value) &&
    typeof value.startMs === "number" &&
    Number.isSafeInteger(value.startMs) &&
    value.startMs >= 0 &&
    isPositiveInteger(value.endMs) &&
    value.endMs > value.startMs &&
    typeof value.phoneme === "string" &&
    value.phoneme.trim().length > 0
  );
}

function isInference(value: unknown): value is Inference {
  return (
    isObject(value) &&
    isUuid(value.inferenceId) &&
    nullable(value.sessionId, isUuid) &&
    typeof value.modelVersionId === "string" &&
    value.modelVersionId.length > 0 &&
    string(value.rawText) &&
    (value.modelKind === "general" ||
      value.modelKind === "personal" ||
      value.modelKind === "unknown") &&
    (value.confidence === null ||
      (typeof value.confidence === "number" && value.confidence >= 0 && value.confidence <= 1)) &&
    Array.isArray(value.segments) &&
    value.segments.every(isSegment) &&
    isTimestamp(value.createdAt)
  );
}

export function isAnnotation(value: unknown): value is Annotation {
  return (
    isObject(value) &&
    isUuid(value.annotationId) &&
    isPositiveInteger(value.revision) &&
    isUuid(value.childId) &&
    isUuid(value.sampleId) &&
    isUuid(value.orgId) &&
    isUuid(value.authorId) &&
    nullable(value.inferenceId, isUuid) &&
    nullable(value.reviewerId, isUuid) &&
    typeof value.confirmedText === "string" &&
    value.confirmedText.length > 0 &&
    Array.isArray(value.types) &&
    value.types.every((kind: unknown) => member(annotationTypes, kind)) &&
    nullable(value.note, string) &&
    member(annotationStatuses, value.status) &&
    nullable(value.reviewReason, string) &&
    isTimestamp(value.createdAt) &&
    nullable(value.reviewedAt, isTimestamp) &&
    (value.approvalEventId === undefined ||
      value.approvalEventId === null ||
      (value.status === "approved" &&
        isUuid(value.approvalEventId) &&
        isUuid(value.reviewerId) &&
        !sameId(value.authorId, value.reviewerId) &&
        isTimestamp(value.reviewedAt)))
  );
}

function isMedia(value: unknown, sample: Sample): value is MediaAccess {
  if (!isObject(value)) return false;
  const path = `/api/v1/recordings/${sample.recordingId}`;
  if (value.status === "available") {
    return (
      value.metadataPath === path &&
      value.mediaPath === `${path}/media?purpose=${sample.purpose}` &&
      isPositiveInteger(value.durationMs)
    );
  }
  return (
    ["forbidden", "missing", "expired", "unavailable"].some((status) => status === value.status) &&
    value.mediaPath === null &&
    value.metadataPath === null &&
    value.durationMs === null
  );
}

export function isDetail(value: unknown): value is Detail {
  if (
    !isObject(value) ||
    !isSample(value.sample) ||
    !isUuid(value.orgId) ||
    !isMedia(value.mediaAccess, value.sample)
  )
    return false;
  const { sample, orgId, mediaAccess } = value;
  const duration = mediaAccess.durationMs ?? 0;
  return (
    Array.isArray(value.inferences) &&
    value.inferences.every(isInference) &&
    value.inferences.every((inference: Inference) =>
      inference.segments.every((segment) => segment.endMs <= duration),
    ) &&
    (value.inferenceStatus === "ready" ||
      value.inferenceStatus === "pending" ||
      value.inferenceStatus === "unavailable") &&
    Array.isArray(value.annotations) &&
    value.annotations.every(isAnnotation) &&
    value.annotations.every(
      (item: Annotation) =>
        sameId(item.sampleId, sample.sampleId) &&
        sameId(item.childId, sample.childId) &&
        sameId(item.orgId, orgId),
    ) &&
    nullable(value.currentRevision, isPositiveInteger) &&
    typeof value.canEdit === "boolean" &&
    typeof value.canReview === "boolean"
  );
}
