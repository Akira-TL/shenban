import type { DataOrigin } from "../consents/contracts.ts";
import {
  isObject,
  isOrigin,
  isPositiveInteger,
  isTimestamp,
  isUuid,
  noLaterThan,
  onlyKeys,
} from "../grants/api/primitives.ts";

export type RecordingPhase =
  | "closed"
  | "checking"
  | "unavailable"
  | "ready"
  | "starting"
  | "recording"
  | "encoding"
  | "review"
  | "reserving"
  | "uploading"
  | "completing"
  | "processing"
  | "upload-error"
  | "job-error"
  | "cancelling"
  | "cancel-error"
  | "succeeded"
  | "failed"
  | "cancelled"
  | "interrupted";

export type RecordingPurpose = "service" | "recognition_adaptation";

export interface PracticeRecordingRef {
  readonly trainingSessionId: string;
  readonly itemId: string;
  readonly attemptId: string;
}

export interface AssessmentRecordingRef {
  readonly orgId: string;
  readonly assessmentId: string;
  readonly questionId: string;
}

export const uploadCeilings = {
  service: { maxDurationMs: 30_000, maxBytes: 960_044 },
  recognition_adaptation: { maxDurationMs: 60_000, maxBytes: 1_920_044 },
} as const;

export const assessmentUploadCeiling = { maxDurationMs: 60_000, maxBytes: 1_920_044 } as const;

function isRecordingPurpose(value: unknown): value is RecordingPurpose {
  return value === "service" || value === "recognition_adaptation";
}

export interface UploadContext {
  readonly childId: string;
  readonly purpose: RecordingPurpose;
  readonly consentId: string;
  readonly available: boolean;
  readonly fixtureOnly: boolean;
  readonly reason: string | null;
  readonly mime: "audio/wav";
  readonly maxBytes: number;
  readonly minDurationMs: number;
  readonly maxDurationMs: number;
  readonly sampleRate: 16000;
  readonly channels: 1;
}

export interface RecordingScope {
  readonly childId: string;
  readonly sessionId: string;
  readonly csrf: string;
  readonly expires: number;
  readonly origin: DataOrigin;
  readonly context: UploadContext;
}

export interface AssessmentRecordingScope extends Pick<
  RecordingScope,
  "childId" | "csrf" | "context" | "sessionId"
> {
  readonly assessment: AssessmentRecordingRef;
}

export type UploadScope = RecordingScope | AssessmentRecordingScope;

export interface Reservation {
  readonly uploadId: string;
  readonly uploadUrl: string;
  readonly expiresAt: string;
}

export type JobStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled";

export interface RecordingJob {
  readonly jobId: string;
  readonly childId: string;
  readonly kind: "recording_processing";
  readonly inputSnapshot: { readonly uploadId: string; readonly purpose: RecordingPurpose };
  readonly status: JobStatus;
  readonly resultRef: string | null;
  readonly errorCode: string | null;
  readonly progress: null;
  readonly parentJobId: null;
  readonly revision: number;
  readonly createdAt: string;
  readonly updatedAt: string;
  readonly createdBy: string;
  readonly dataOrigin: DataOrigin;
}

function fields<const K extends readonly string[]>(
  value: unknown,
  keys: K,
): value is { [P in K[number]]: unknown } {
  return isObject(value) && onlyKeys(value, keys) && keys.every((key) => Object.hasOwn(value, key));
}

function isUploadContext(
  value: unknown,
  ceiling?: Pick<UploadContext, "maxDurationMs" | "maxBytes">,
): value is UploadContext {
  if (
    !fields(value, [
      "childId",
      "purpose",
      "consentId",
      "available",
      "fixtureOnly",
      "reason",
      "mime",
      "maxBytes",
      "minDurationMs",
      "maxDurationMs",
      "sampleRate",
      "channels",
    ]) ||
    !isRecordingPurpose(value.purpose)
  )
    return false;
  const limits = ceiling ?? uploadCeilings[value.purpose];
  return (
    isUuid(value.childId) &&
    isUuid(value.consentId) &&
    typeof value.available === "boolean" &&
    typeof value.fixtureOnly === "boolean" &&
    (value.reason === null ||
      (typeof value.reason === "string" && value.reason.trim().length > 0)) &&
    value.mime === "audio/wav" &&
    value.sampleRate === 16000 &&
    value.channels === 1 &&
    isPositiveInteger(value.maxBytes) &&
    value.maxBytes <= limits.maxBytes &&
    value.maxBytes >= 3244 &&
    isPositiveInteger(value.minDurationMs) &&
    value.minDurationMs >= 100 &&
    isPositiveInteger(value.maxDurationMs) &&
    value.maxDurationMs >= value.minDurationMs &&
    value.maxDurationMs <= limits.maxDurationMs
  );
}

export function isContext(value: unknown): value is UploadContext {
  return isUploadContext(value);
}

export function isAssessmentContext(value: unknown): value is UploadContext {
  return isUploadContext(value, assessmentUploadCeiling) && value.purpose === "service";
}

export function isReservation(value: unknown): value is Reservation {
  return (
    fields(value, ["uploadId", "uploadUrl", "expiresAt"]) &&
    isUuid(value.uploadId) &&
    value.uploadUrl === `/api/v1/recordings/uploads/${value.uploadId}/content` &&
    isTimestamp(value.expiresAt)
  );
}

export function isAccepted(value: unknown): value is { readonly jobId: string } {
  return fields(value, ["jobId"]) && isUuid(value.jobId);
}

export function isJob(value: unknown): value is RecordingJob {
  return (
    fields(value, [
      "jobId",
      "childId",
      "kind",
      "inputSnapshot",
      "status",
      "progress",
      "parentJobId",
      "resultRef",
      "errorCode",
      "revision",
      "createdAt",
      "updatedAt",
      "createdBy",
      "dataOrigin",
    ]) &&
    isUuid(value.jobId) &&
    isUuid(value.childId) &&
    value.kind === "recording_processing" &&
    fields(value.inputSnapshot, ["uploadId", "purpose"]) &&
    isUuid(value.inputSnapshot.uploadId) &&
    isRecordingPurpose(value.inputSnapshot.purpose) &&
    value.progress === null &&
    value.parentJobId === null &&
    (value.status === "succeeded" ? isUuid(value.resultRef) : value.resultRef === null) &&
    (value.status === "failed"
      ? typeof value.errorCode === "string" && value.errorCode.length > 0
      : value.errorCode === null) &&
    (value.status === "queued" ||
      value.status === "running" ||
      value.status === "succeeded" ||
      value.status === "failed" ||
      value.status === "cancelled") &&
    isPositiveInteger(value.revision) &&
    isTimestamp(value.createdAt) &&
    isTimestamp(value.updatedAt) &&
    noLaterThan(value.createdAt, value.updatedAt) &&
    isUuid(value.createdBy) &&
    isOrigin(value.dataOrigin)
  );
}

export class RecordingError extends Error {
  readonly status: number;
  constructor(message: string, status = 0) {
    super(message);
    this.status = status;
  }
}
