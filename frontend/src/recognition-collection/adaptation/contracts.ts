import { sameId } from "../../grants/api/primitives.ts";
import {
  isObject,
  isPositiveInteger,
  isTimestamp,
  isUuid,
  noLaterThan,
  nullable,
} from "../../member-invitations/primitives.ts";

export const phases = ["preparing", "modeling", "training", "validating"] as const;
const statuses = ["queued", "running", "cancelling", "succeeded", "failed", "cancelled"] as const;

export interface BuildScope {
  readonly collectionId: string;
  readonly childId: string;
  readonly consentId: string;
}

export interface JobTarget {
  readonly jobId: string;
  readonly childId: string;
  readonly collectionId: string | null;
}

interface SampleCounts<T> {
  readonly trainingSamples: T;
  readonly validationSamples: T;
  readonly testSamples: T;
}

interface InputSnapshot extends SampleCounts<number> {
  readonly planVersionId: string;
  readonly policyRef: string;
  readonly modelRevision: string;
}

interface ReadyEvent {
  readonly eventId: string;
  readonly profileId: string;
  readonly version: number;
}

export interface AdaptationJob extends BuildScope {
  readonly jobId: string;
  readonly kind: "recognition_adaptation";
  readonly status: (typeof statuses)[number];
  readonly phase: (typeof phases)[number] | null;
  readonly progress: number | null;
  readonly revision: number;
  readonly createdAt: string;
  readonly updatedAt: string;
  readonly createdBy: string;
  readonly parentJobId: string | null;
  readonly resultRef: string | null;
  readonly readyEvent?: ReadyEvent;
  readonly errorCode: string | null;
  readonly inputSnapshot: InputSnapshot;
}

export interface BuildPreview extends BuildScope, SampleCounts<number | null> {
  readonly collectionRevision: number;
  readonly available: boolean;
  readonly reason: string | null;
  readonly errorCode: string | null;
  readonly minimumTrainingSamples: number | null;
  readonly requiredValidationSamples: number | null;
  readonly requiredTestSamples: number | null;
  readonly latestJob: AdaptationJob | null;
}

export type JobAction = "cancel" | "retry";
export interface Operation<K extends "build" | JobAction> {
  readonly kind: K;
  readonly key: string;
  readonly expectedRevision: number;
}

export function jobAction(job: AdaptationJob): JobAction | null {
  if (job.status === "queued" || job.status === "running") return "cancel";
  return job.status === "failed" || job.status === "cancelled" ? "retry" : null;
}

function text(value: unknown): value is string {
  return typeof value === "string";
}

function count(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

function hasCounts<T>(
  value: object,
  valid: (count: unknown) => count is T,
): value is SampleCounts<T> {
  return (
    "trainingSamples" in value &&
    valid(value.trainingSamples) &&
    "validationSamples" in value &&
    valid(value.validationSamples) &&
    "testSamples" in value &&
    valid(value.testSamples)
  );
}

function isScope(value: object): value is BuildScope {
  return (
    "collectionId" in value &&
    isUuid(value.collectionId) &&
    "childId" in value &&
    isUuid(value.childId) &&
    "consentId" in value &&
    isUuid(value.consentId)
  );
}

function isInput(value: unknown): value is InputSnapshot {
  return (
    isObject(value) &&
    hasCounts(value, count) &&
    "planVersionId" in value &&
    isUuid(value.planVersionId) &&
    "policyRef" in value &&
    isUuid(value.policyRef) &&
    "modelRevision" in value &&
    text(value.modelRevision) &&
    value.modelRevision.trim().length > 0
  );
}

function isReadyEvent(value: unknown, resultRef: string): value is ReadyEvent {
  return (
    isObject(value) &&
    "eventId" in value &&
    isUuid(value.eventId) &&
    "profileId" in value &&
    isUuid(value.profileId) &&
    sameId(value.profileId, resultRef) &&
    "version" in value &&
    isPositiveInteger(value.version)
  );
}

export function isJob(value: unknown): value is AdaptationJob {
  return (
    isObject(value) &&
    isScope(value) &&
    "jobId" in value &&
    isUuid(value.jobId) &&
    "kind" in value &&
    value.kind === "recognition_adaptation" &&
    "status" in value &&
    statuses.some((status) => status === value.status) &&
    "phase" in value &&
    (value.phase === null || phases.some((phase) => phase === value.phase)) &&
    "progress" in value &&
    (value.progress === null ||
      (typeof value.progress === "number" && value.progress >= 0 && value.progress <= 100)) &&
    "revision" in value &&
    isPositiveInteger(value.revision) &&
    "createdAt" in value &&
    isTimestamp(value.createdAt) &&
    "updatedAt" in value &&
    isTimestamp(value.updatedAt) &&
    noLaterThan(value.createdAt, value.updatedAt) &&
    "createdBy" in value &&
    isUuid(value.createdBy) &&
    "parentJobId" in value &&
    nullable(value.parentJobId, isUuid) &&
    "resultRef" in value &&
    nullable(value.resultRef, isUuid) &&
    (!("readyEvent" in value) ||
      (value.status === "succeeded" &&
        value.resultRef !== null &&
        isReadyEvent(value.readyEvent, value.resultRef))) &&
    "errorCode" in value &&
    nullable(value.errorCode, text) &&
    "inputSnapshot" in value &&
    isInput(value.inputSnapshot)
  );
}

export function isPreview(value: unknown): value is BuildPreview {
  const optionalCount = (item: unknown): item is number | null => nullable(item, count);
  return (
    isObject(value) &&
    isScope(value) &&
    hasCounts(value, optionalCount) &&
    "collectionRevision" in value &&
    isPositiveInteger(value.collectionRevision) &&
    "available" in value &&
    typeof value.available === "boolean" &&
    "reason" in value &&
    nullable(value.reason, text) &&
    "errorCode" in value &&
    nullable(value.errorCode, text) &&
    "minimumTrainingSamples" in value &&
    optionalCount(value.minimumTrainingSamples) &&
    "requiredValidationSamples" in value &&
    optionalCount(value.requiredValidationSamples) &&
    "requiredTestSamples" in value &&
    optionalCount(value.requiredTestSamples) &&
    "latestJob" in value &&
    nullable(value.latestJob, isJob)
  );
}

export function isAccepted(value: unknown): value is { readonly jobId: string } {
  return isObject(value) && "jobId" in value && isUuid(value.jobId);
}
