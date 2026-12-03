import { isList, isPositiveInteger, isRevision, isUuid } from "../grants/api/primitives.ts";
import { childPath, exchange, invalid, request } from "./api.ts";
import type { Workspace } from "./api.ts";
import { isObject } from "./contracts.ts";
import type { Collection } from "./contracts.ts";

export interface Candidate {
  readonly sourceSampleId: string;
  readonly sourceRevision: number;
  readonly recordingId: string;
  readonly itemId: string;
  readonly text: string;
  readonly durationMs: number;
}

interface Plan {
  readonly versionId: string;
  readonly title: string;
}

interface Directory {
  readonly childId: string;
  readonly consentId: string;
  readonly plans: readonly Plan[];
  readonly planVersionId: string | null;
  readonly candidates: readonly Candidate[];
}

export interface ReusedSample {
  readonly reuseId: string;
  readonly sourceSampleId: string;
  readonly recordingId: string;
  readonly collectionId: string;
  readonly childId: string;
  readonly itemId: string;
  readonly quality: {
    readonly status: "accepted" | "rejected";
    readonly algorithmVersion: string;
    readonly reasons: readonly string[];
    readonly metrics: { readonly durationMs: number; readonly sampleRate: number };
  };
}

export interface ReuseList {
  readonly collectionId: string;
  readonly childId: string;
  readonly revision: number;
  readonly samples: readonly ReusedSample[];
}

interface Result {
  readonly sample: ReusedSample;
  readonly confirmed: boolean;
  readonly collectionRevision: number;
}

function text(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

function candidate(value: unknown): value is Candidate {
  return (
    isObject(value) &&
    [value.sourceSampleId, value.recordingId, value.itemId].every(isUuid) &&
    isPositiveInteger(value.sourceRevision) &&
    isPositiveInteger(value.durationMs) &&
    text(value.text)
  );
}

function plan(value: unknown): value is Plan {
  return isObject(value) && isUuid(value.versionId) && text(value.title);
}

function directory(value: unknown): value is Directory {
  return (
    isObject(value) &&
    isUuid(value.childId) &&
    isUuid(value.consentId) &&
    isList(value.plans, plan) &&
    (value.planVersionId === null || isUuid(value.planVersionId)) &&
    isList(value.candidates, candidate)
  );
}

function sample(value: unknown): value is ReusedSample {
  if (!isObject(value) || !isObject(value.quality) || !isObject(value.quality.metrics))
    return false;
  const quality = value.quality;
  const metrics = value.quality.metrics;
  return (
    [
      value.reuseId,
      value.sourceSampleId,
      value.recordingId,
      value.collectionId,
      value.childId,
      value.itemId,
    ].every(isUuid) &&
    (quality.status === "accepted" || quality.status === "rejected") &&
    text(quality.algorithmVersion) &&
    isList(quality.reasons, text) &&
    isRevision(metrics.durationMs) &&
    isPositiveInteger(metrics.sampleRate)
  );
}

function list(value: unknown): value is ReuseList {
  return (
    isObject(value) &&
    isUuid(value.childId) &&
    isUuid(value.collectionId) &&
    isPositiveInteger(value.revision) &&
    isList(value.samples, sample)
  );
}

function outcome(value: unknown): value is Result {
  return (
    isObject(value) &&
    isPositiveInteger(value.collectionRevision) &&
    typeof value.confirmed === "boolean" &&
    sample(value.sample) &&
    (!value.confirmed || value.sample.quality.status === "accepted")
  );
}

export async function readReuseDirectory(
  workspace: Workspace,
  planId: string | null,
  signal: AbortSignal,
) {
  const query = planId ? `?${new URLSearchParams({ planVersionId: planId })}` : "";
  const value = await request(childPath(workspace) + "/voice-reuse" + query, directory, signal);
  if (value.childId !== workspace.childId || (planId && value.planVersionId !== planId))
    throw invalid();
  return value;
}

const collectionPath = (id: string) => `/collections/${id}/voice-reuses`;

export async function readReuses(
  workspace: Workspace,
  collection: Collection,
  signal: AbortSignal,
) {
  const value = await request(collectionPath(collection.collectionId), list, signal);
  if (
    value.childId !== workspace.childId ||
    value.collectionId !== collection.collectionId ||
    value.samples.some(
      (item) => item.childId !== workspace.childId || item.collectionId !== collection.collectionId,
    )
  )
    throw invalid();
  return value;
}

export async function confirmReuse(
  workspace: Workspace,
  batch: Collection,
  selected: Candidate,
  key: string,
  signal: AbortSignal,
) {
  const value = await request(collectionPath(batch.collectionId), outcome, signal, {
    method: "POST",
    workspace,
    key,
    body: {
      sourceSampleId: selected.sourceSampleId,
      sourceRevision: selected.sourceRevision,
      itemId: selected.itemId,
      expectedRevision: batch.revision,
      reuseConfirmed: true,
    },
  });
  if (
    value.sample.childId !== workspace.childId ||
    value.sample.collectionId !== batch.collectionId ||
    value.sample.sourceSampleId !== selected.sourceSampleId ||
    value.sample.itemId !== selected.itemId ||
    value.sample.recordingId !== selected.recordingId ||
    value.collectionRevision < batch.revision
  )
    throw invalid();
  return value;
}

export async function removeReuse(
  workspace: Workspace,
  batch: Collection,
  reuseId: string,
  reason: string,
  key: string,
  signal: AbortSignal,
) {
  await exchange(`${collectionPath(batch.collectionId)}/${reuseId}`, 204, signal, {
    method: "DELETE",
    workspace,
    key,
    body: { expectedRevision: batch.revision, reason },
  });
}

export function originalPath(recordingId: string): string {
  return `/api/v1/recordings/${recordingId}/media?purpose=recognition_adaptation`;
}
