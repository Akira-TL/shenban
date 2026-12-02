import { isRevision, sameId, uniqueIds } from "../../grants/api/primitives.ts";
import {
  isList,
  isObject,
  isPositiveInteger,
  isTimestamp,
  isUuid,
  noLaterThan,
  nullable,
} from "../../member-invitations/primitives.ts";
import { isCollection, isPlan } from "../contracts.ts";
import type { CollectionPlanVersion, CollectionView } from "../contracts.ts";

export const purpose = "recognition_adaptation";

export type CheckResult = "pass" | "fail" | "unknown";
type QualityStatus = "accepted" | "rejected";

export interface QualityReport {
  readonly status: QualityStatus;
  readonly algorithmVersion: string;
  readonly reasons: readonly string[];
  readonly checks: Readonly<Record<"volume" | "noise" | "duration", CheckResult>>;
  readonly metrics: {
    readonly durationMs: number;
    readonly sampleRate: number;
    readonly rmsDbfs: number | null;
    readonly peakDbfs: number | null;
    readonly noiseFloorDbfs: number | null;
    readonly clippedFraction: number | null;
  };
}

export interface SampleReceipt {
  readonly sampleId: string;
  readonly qualityJobId: string;
}

export interface SampleView extends SampleReceipt {
  readonly collectionId: string;
  readonly childId: string;
  readonly itemId: string;
  readonly attemptId: string;
  readonly recordingId: string;
  readonly purpose: typeof purpose;
  readonly status: "quality_pending" | "quality_failed" | QualityStatus;
  readonly confirmed: boolean;
  readonly quality: QualityReport | null;
  readonly revision: number;
  readonly createdAt: string;
  readonly updatedAt: string;
  readonly createdBy: string;
}

export interface CaptureContext {
  readonly collection: CollectionView;
  readonly plan: CollectionPlanVersion;
  readonly recordingAvailable: boolean;
  readonly unavailableReason: string | null;
  readonly samples: readonly SampleView[];
}

export interface QualityJob {
  readonly kind: "recording_quality";
  readonly jobId: string;
  readonly childId: string;
  readonly status: "queued" | "running" | "succeeded" | "failed";
  readonly sample: SampleView;
  readonly errorCode: string | null;
  readonly revision: number;
  readonly createdAt: string;
  readonly updatedAt: string;
  readonly createdBy: string;
}

export interface SampleConfirmation {
  readonly sample: SampleView;
  readonly confirmedCount: number;
  readonly collectionRevision: number;
}

function has<const K extends string>(value: unknown, ...keys: K[]): value is Record<K, unknown> {
  return isObject(value) && keys.every((key) => Object.hasOwn(value, key));
}

function text(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

function check(value: unknown): value is CheckResult {
  return value === "pass" || value === "fail" || value === "unknown";
}

function dbfs(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value) && value <= 0;
}

function fraction(value: unknown): value is number {
  return typeof value === "number" && value >= 0 && value <= 1;
}

function isQuality(value: unknown): value is QualityReport {
  if (!has(value, "status", "algorithmVersion", "reasons", "checks", "metrics")) return false;
  const { checks, metrics } = value;
  return (
    (value.status === "accepted" || value.status === "rejected") &&
    text(value.algorithmVersion) &&
    isList(value.reasons, text) &&
    has(checks, "volume", "noise", "duration") &&
    check(checks.volume) &&
    check(checks.noise) &&
    check(checks.duration) &&
    has(
      metrics,
      "durationMs",
      "sampleRate",
      "rmsDbfs",
      "peakDbfs",
      "noiseFloorDbfs",
      "clippedFraction",
    ) &&
    isRevision(metrics.durationMs) &&
    isPositiveInteger(metrics.sampleRate) &&
    nullable(metrics.rmsDbfs, dbfs) &&
    nullable(metrics.peakDbfs, dbfs) &&
    nullable(metrics.noiseFloorDbfs, dbfs) &&
    nullable(metrics.clippedFraction, fraction)
  );
}

export function isSampleReceipt(value: unknown): value is SampleReceipt {
  return (
    has(value, "sampleId", "qualityJobId") && isUuid(value.sampleId) && isUuid(value.qualityJobId)
  );
}

function isVersioned(value: unknown): boolean {
  return (
    has(value, "revision", "createdAt", "updatedAt", "createdBy") &&
    isPositiveInteger(value.revision) &&
    isTimestamp(value.createdAt) &&
    isTimestamp(value.updatedAt) &&
    noLaterThan(value.createdAt, value.updatedAt) &&
    isUuid(value.createdBy)
  );
}

function isSample(value: unknown): value is SampleView {
  if (
    !isSampleReceipt(value) ||
    !has(
      value,
      "collectionId",
      "childId",
      "itemId",
      "attemptId",
      "recordingId",
      "purpose",
      "status",
      "confirmed",
      "quality",
    )
  )
    return false;
  const { status, quality } = value;
  return (
    [value.collectionId, value.childId, value.itemId, value.attemptId, value.recordingId].every(
      isUuid,
    ) &&
    value.purpose === purpose &&
    typeof value.confirmed === "boolean" &&
    (!value.confirmed || status === "accepted") &&
    (status === "accepted" || status === "rejected"
      ? isQuality(quality) && quality.status === status
      : (status === "quality_pending" || status === "quality_failed") && quality === null) &&
    isVersioned(value)
  );
}

export function isCapture(value: unknown): value is CaptureContext {
  if (
    !has(value, "collection", "plan", "recordingAvailable", "unavailableReason", "samples") ||
    !isCollection(value.collection) ||
    !isPlan(value.plan) ||
    !isList(value.samples, isSample) ||
    typeof value.recordingAvailable !== "boolean" ||
    !nullable(value.unavailableReason, text)
  )
    return false;
  const { collection, plan, samples } = value;
  const items = new Set(plan.items.map((item) => item.itemId.toLowerCase()));
  const confirmed = new Set(collection.confirmedItemIds.map((id) => id.toLowerCase()));
  return (
    sameId(plan.collectionPlanVersionId, collection.collectionPlanVersionId) &&
    collection.confirmedItemIds.every((id) => items.has(id.toLowerCase())) &&
    uniqueIds(samples.map((sample) => sample.sampleId)) &&
    uniqueIds(samples.filter((sample) => sample.confirmed).map((sample) => sample.itemId)) &&
    samples.every(
      (sample) =>
        sameId(sample.collectionId, collection.collectionId) &&
        sameId(sample.childId, collection.childId) &&
        items.has(sample.itemId.toLowerCase()) &&
        (!sample.confirmed || confirmed.has(sample.itemId.toLowerCase())),
    )
  );
}

export function isQualityJob(value: unknown): value is QualityJob {
  if (
    !has(value, "kind", "jobId", "childId", "status", "sample", "errorCode") ||
    value.kind !== "recording_quality" ||
    !isUuid(value.jobId) ||
    !isUuid(value.childId) ||
    !isSample(value.sample) ||
    !sameId(value.jobId, value.sample.qualityJobId) ||
    !sameId(value.childId, value.sample.childId) ||
    !isVersioned(value)
  )
    return false;
  const { status, sample, errorCode } = value;
  if (status === "failed") return sample.status === "quality_failed" && text(errorCode);
  if (errorCode !== null) return false;
  if (status === "succeeded") return sample.quality !== null;
  return (status === "queued" || status === "running") && sample.status === "quality_pending";
}

export function isConfirmation(value: unknown): value is SampleConfirmation {
  return (
    has(value, "sample", "confirmedCount", "collectionRevision") &&
    isSample(value.sample) &&
    value.sample.confirmed &&
    isPositiveInteger(value.confirmedCount) &&
    isPositiveInteger(value.collectionRevision)
  );
}
