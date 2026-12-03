import {
  isList,
  isObject as isPlainObject,
  isPositiveInteger,
  isRevision,
  isTimestamp,
  isUuid,
  nullable,
  sameId,
} from "../grants/api/primitives.ts";
import { isPlan } from "../recognition-collection/contracts.ts";
import type { CollectionPlanVersion } from "../recognition-collection/contracts.ts";
import { isPresetKey, type PresetKey } from "./presets.ts";

export const purpose = "voice_synthesis";

export function isObject(value: unknown): value is Record<string, unknown> {
  return isPlainObject(value);
}

export interface Voice {
  readonly voiceId: string;
  readonly childId: string | null;
  readonly versionId: string;
  readonly version: number;
  readonly kind: "preset" | "personal";
  readonly presetKey?: PresetKey;
  readonly label: string;
  readonly status: "ready" | "unavailable" | "revoked";
  readonly enabled: boolean;
  readonly disabledReason: string | null;
  readonly revision?: number;
}

export interface VoiceDirectory {
  readonly childId: string;
  readonly consentId: string | null;
  readonly canManage: boolean;
  readonly collectionAvailable: boolean;
  readonly collectionPlanVersionId: string | null;
  readonly collectionUnavailableReason: string | null;
  readonly voices: readonly Voice[];
  readonly selectedVoiceId: string | null;
  readonly selectedVoiceVersion: string | null;
  readonly selectionAvailable: boolean;
  readonly revision: number;
}

export function isVoiceAvailable(
  voice: Voice | undefined,
): voice is Voice & { readonly status: "ready"; readonly enabled: true } {
  return voice?.status === "ready" && voice.enabled;
}

export function savedVoice(directory: VoiceDirectory): Voice | undefined {
  if (!directory.selectionAvailable) return undefined;
  return directory.voices.find(
    (voice) =>
      voice.voiceId === directory.selectedVoiceId &&
      voice.versionId === directory.selectedVoiceVersion &&
      isVoiceAvailable(voice),
  );
}

export function isVoice(value: unknown): value is Voice {
  return (
    isObject(value) &&
    isUuid(value.voiceId) &&
    isUuid(value.versionId) &&
    isPositiveInteger(value.version) &&
    (value.kind === "preset"
      ? value.childId === null &&
        value.revision === undefined &&
        (value.presetKey === undefined || isPresetKey(value.presetKey))
      : value.kind === "personal" &&
        isUuid(value.childId) &&
        isPositiveInteger(value.revision) &&
        value.presetKey === undefined) &&
    typeof value.label === "string" &&
    (value.status === "ready" || value.status === "unavailable" || value.status === "revoked") &&
    typeof value.enabled === "boolean" &&
    nullable(value.disabledReason, isString)
  );
}

export function isString(value: unknown): value is string {
  return typeof value === "string";
}

export function isDirectory(value: unknown): value is VoiceDirectory {
  return (
    isObject(value) &&
    isUuid(value.childId) &&
    nullable(value.consentId, isUuid) &&
    typeof value.canManage === "boolean" &&
    typeof value.collectionAvailable === "boolean" &&
    nullable(value.collectionPlanVersionId, isUuid) &&
    nullable(value.collectionUnavailableReason, isString) &&
    isList(value.voices, isVoice) &&
    value.voices.every((voice) => voice.childId === null || voice.childId === value.childId) &&
    nullable(value.selectedVoiceId, isUuid) &&
    nullable(value.selectedVoiceVersion, isUuid) &&
    typeof value.selectionAvailable === "boolean" &&
    isRevision(value.revision)
  );
}

export interface Collection {
  readonly collectionId: string;
  readonly childId: string;
  readonly kind: "voice";
  readonly collectionPlanVersionId: string;
  readonly consentId: string;
  readonly status: "draft" | "discarded";
  readonly revision: number;
  readonly confirmedItemIds: readonly string[];
}

export function isCollection(value: unknown): value is Collection {
  return (
    isObject(value) &&
    isUuid(value.collectionId) &&
    isUuid(value.childId) &&
    isUuid(value.consentId) &&
    isUuid(value.collectionPlanVersionId) &&
    value.kind === "voice" &&
    (value.status === "draft" || value.status === "discarded") &&
    isPositiveInteger(value.revision) &&
    isList(value.confirmedItemIds, isUuid)
  );
}

export interface CollectionPlans {
  readonly childId: string;
  readonly consentId: string | null;
  readonly plans: readonly CollectionPlanVersion[];
}

export function isPlans(value: unknown): value is CollectionPlans {
  return (
    isObject(value) &&
    isUuid(value.childId) &&
    value.kind === "voice" &&
    nullable(value.consentId, isUuid) &&
    isList(value.plans, isPlan)
  );
}

export interface SampleReceipt {
  readonly sampleId: string;
  readonly qualityJobId: string;
}

export function isSampleReceipt(value: unknown): value is SampleReceipt {
  return isObject(value) && isUuid(value.sampleId) && isUuid(value.qualityJobId);
}

interface Quality {
  readonly algorithmVersion: string;
  readonly status: "accepted" | "rejected";
  readonly reasons: readonly string[];
  readonly metrics: { readonly durationMs: number; readonly sampleRate: number };
}

function isQuality(value: unknown): value is Quality {
  return (
    isObject(value) &&
    isString(value.algorithmVersion) &&
    (value.status === "accepted" || value.status === "rejected") &&
    isList(value.reasons, isString) &&
    isObject(value.metrics) &&
    isRevision(value.metrics.durationMs) &&
    isPositiveInteger(value.metrics.sampleRate)
  );
}

export interface Sample extends SampleReceipt {
  readonly itemId: string;
  readonly recordingId: string;
  readonly collectionId: string;
  readonly childId: string;
  readonly status: "quality_pending" | "quality_failed" | "accepted" | "rejected";
  readonly confirmed: boolean;
  readonly revision: number;
  readonly quality: Quality | null;
}

export function isSample(value: unknown): value is Sample {
  return (
    isObject(value) &&
    isSampleReceipt(value) &&
    isUuid(value.itemId) &&
    isUuid(value.recordingId) &&
    isUuid(value.collectionId) &&
    isUuid(value.childId) &&
    value.purpose === purpose &&
    (value.status === "quality_pending" ||
      value.status === "quality_failed" ||
      value.status === "accepted" ||
      value.status === "rejected") &&
    typeof value.confirmed === "boolean" &&
    isPositiveInteger(value.revision) &&
    nullable(value.quality, isQuality)
  );
}

export interface Capture {
  readonly collection: Collection;
  readonly plan: CollectionPlanVersion;
  readonly recordingAvailable: boolean;
  readonly unavailableReason: string | null;
  readonly samples: readonly Sample[];
}

export function isCapture(value: unknown): value is Capture {
  if (
    !isObject(value) ||
    !isCollection(value.collection) ||
    !isPlan(value.plan) ||
    typeof value.recordingAvailable !== "boolean" ||
    !nullable(value.unavailableReason, isString) ||
    !isList(value.samples, isSample)
  )
    return false;
  const { collection, plan, samples } = value;
  return (
    collection.collectionPlanVersionId === plan.collectionPlanVersionId &&
    samples.every(
      (item) =>
        item.childId === collection.childId && item.collectionId === collection.collectionId,
    )
  );
}

export type JobStatus =
  "queued" | "running" | "validating" | "cancel_requested" | "cancelled" | "failed" | "succeeded";
const states: readonly JobStatus[] = [
  "queued",
  "running",
  "validating",
  "cancel_requested",
  "cancelled",
  "failed",
  "succeeded",
];

interface VoiceReadyEvent {
  readonly eventId: string;
  readonly voiceId: string;
  readonly versionId: string;
  readonly version: number;
}

export interface VoiceJob {
  readonly jobId: string;
  readonly childId: string;
  readonly collectionId: string;
  readonly consentId: string;
  readonly status: JobStatus;
  readonly progress: number | null;
  readonly errorCode: string | null;
  readonly parentJobId: string | null;
  readonly resultRef: string | null;
  readonly readyEvent?: VoiceReadyEvent;
  readonly revision: number;
}

function isReadyEvent(value: unknown, resultRef: string): value is VoiceReadyEvent {
  return (
    isObject(value) &&
    isUuid(value.eventId) &&
    isUuid(value.voiceId) &&
    sameId(value.voiceId, resultRef) &&
    isUuid(value.versionId) &&
    isPositiveInteger(value.version)
  );
}

export function isJob(value: unknown): value is VoiceJob {
  return (
    isObject(value) &&
    value.kind === "voice_build" &&
    [value.jobId, value.childId, value.collectionId, value.consentId].every(isUuid) &&
    states.some((status) => status === value.status) &&
    (value.progress === null || (isRevision(value.progress) && value.progress <= 100)) &&
    nullable(value.errorCode, isString) &&
    nullable(value.parentJobId, isUuid) &&
    (value.status === "succeeded"
      ? isUuid(value.resultRef) &&
        (!("readyEvent" in value) || isReadyEvent(value.readyEvent, value.resultRef))
      : value.resultRef === null && !("readyEvent" in value)) &&
    isPositiveInteger(value.revision)
  );
}

export interface BuildPreview {
  readonly collectionId: string;
  readonly childId: string;
  readonly consentId: string;
  readonly collectionRevision: number;
  readonly available: boolean;
  readonly reason: string | null;
  readonly sampleCount: number | null;
  readonly minimumSamples: number | null;
  readonly sampleRate: number | null;
  readonly latestJob: VoiceJob | null;
}

export function isBuildPreview(value: unknown): value is BuildPreview {
  return (
    isObject(value) &&
    isUuid(value.collectionId) &&
    isUuid(value.childId) &&
    isUuid(value.consentId) &&
    isPositiveInteger(value.collectionRevision) &&
    typeof value.available === "boolean" &&
    nullable(value.reason, isString) &&
    nullable(value.sampleCount, isRevision) &&
    nullable(value.minimumSamples, isPositiveInteger) &&
    nullable(value.sampleRate, isPositiveInteger) &&
    nullable(value.latestJob, isJob) &&
    (value.latestJob === null ||
      (sameId(value.latestJob.collectionId, value.collectionId) &&
        sameId(value.latestJob.childId, value.childId) &&
        sameId(value.latestJob.consentId, value.consentId)))
  );
}

export interface Selection {
  readonly voiceId: string;
  readonly voiceVersion: string;
  readonly revision: number;
}

export function isSelection(value: unknown): value is Selection {
  return (
    isObject(value) &&
    isUuid(value.voiceId) &&
    isUuid(value.voiceVersion) &&
    isPositiveInteger(value.revision)
  );
}

export interface GuardianProof {
  readonly guardianProofRef: string;
  readonly expiresAt: string;
}

export function isProof(value: unknown): value is GuardianProof {
  return isObject(value) && isUuid(value.guardianProofRef) && isTimestamp(value.expiresAt);
}
