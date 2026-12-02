import { isGrantReadMeta, isGrantWriteMeta } from "../../grants/api/metadata.ts";
import { sameId } from "../../grants/api/primitives.ts";
import { CollectionError, collectionResponse, exchange } from "../api.ts";
import type { CollectionView } from "../contracts.ts";
import { isCapture, isConfirmation, isQualityJob, isSampleReceipt } from "./contracts.ts";
import type { SampleReceipt, SampleView } from "./contracts.ts";

type SampleInput = Pick<SampleView, "itemId" | "attemptId" | "recordingId">;
export interface Submission {
  readonly key: string;
  readonly input: SampleInput;
}
export interface Confirmation {
  readonly key: string;
  readonly sample: SampleView;
  readonly previous: SampleView | undefined;
}

export interface Removal {
  readonly key: string;
  readonly sampleId: string;
  readonly expectedRevision: number;
  readonly reason: string;
}

const path = (collectionId: string) => `/api/v1/collections/${collectionId}`;
const invalid = (uncertain = false) =>
  new CollectionError("当前题目或录音回执无法核对，请重新读取。", 0, uncertain);

function write(key: string, csrf: string, body: object, method = "POST"): RequestInit {
  return {
    method,
    headers: {
      "Content-Type": "application/json",
      "X-CSRF-Token": csrf,
      "Idempotency-Key": key,
    },
    body: JSON.stringify(body),
  };
}

export function sampleMediaPath(sample: SampleView): string {
  return `/api/v1/recordings/${sample.recordingId}/media?purpose=${sample.purpose}`;
}

export async function checkSampleMedia(sample: SampleView, signal: AbortSignal): Promise<void> {
  const response = await collectionResponse(sampleMediaPath(sample), 206, signal, {
    headers: { Range: "bytes=0-0" },
  });
  await response.body?.cancel();
}

export async function removeSample(request: Removal, csrf: string, signal: AbortSignal) {
  await collectionResponse(
    `/api/v1/samples/${request.sampleId}`,
    204,
    signal,
    write(
      request.key,
      csrf,
      { expectedRevision: request.expectedRevision, reason: request.reason },
      "DELETE",
    ),
  );
}

export async function readCapture(draft: CollectionView, signal: AbortSignal) {
  const { data, meta } = await exchange(
    path(draft.collectionId) + "/capture",
    200,
    isCapture,
    isGrantReadMeta,
    signal,
  );
  const { collection } = data;
  if (
    !sameId(collection.collectionId, draft.collectionId) ||
    !sameId(collection.childId, draft.childId) ||
    !sameId(collection.collectionPlanVersionId, draft.collectionPlanVersionId) ||
    !sameId(collection.consentId, draft.consentId) ||
    collection.status !== "draft"
  )
    throw new CollectionError("当前采集计划或录音用途已变化，请核对采集计划。", 410);
  if (collection.revision < draft.revision || meta.revision !== collection.revision)
    throw invalid();
  return data;
}

export async function submitSample(
  collectionId: string,
  request: Submission,
  csrf: string,
  signal: AbortSignal,
) {
  const { data, meta } = await exchange(
    path(collectionId) + "/samples",
    202,
    isSampleReceipt,
    isGrantWriteMeta,
    signal,
    write(request.key, csrf, request.input),
  );
  if (!sameId(meta.operationId, request.key)) throw invalid(true);
  return data;
}

export function matchesInput(sample: SampleView, input: SampleInput): boolean {
  return (
    sameId(sample.itemId, input.itemId) &&
    sameId(sample.attemptId, input.attemptId) &&
    sameId(sample.recordingId, input.recordingId)
  );
}

export async function readQualityJob(
  collection: CollectionView,
  receipt: SampleReceipt,
  input: SampleInput,
  signal: AbortSignal,
) {
  const { data, meta } = await exchange(
    `/api/v1/jobs/${receipt.qualityJobId}`,
    200,
    isQualityJob,
    isGrantReadMeta,
    signal,
  );
  const { sample } = data;
  if (
    !sameId(data.jobId, receipt.qualityJobId) ||
    !sameId(sample.sampleId, receipt.sampleId) ||
    !sameId(sample.childId, collection.childId) ||
    !sameId(sample.collectionId, collection.collectionId) ||
    !matchesInput(sample, input) ||
    meta.revision !== data.revision
  )
    throw invalid();
  return data;
}

export async function confirmSample(request: Confirmation, csrf: string, signal: AbortSignal) {
  const original = request.sample;
  const { data, meta } = await exchange(
    `/api/v1/samples/${original.sampleId}/confirm`,
    200,
    isConfirmation,
    isGrantWriteMeta,
    signal,
    write(request.key, csrf, {
      expectedRevision: original.revision,
      ...(request.previous ? { replacesSampleId: request.previous.sampleId } : {}),
    }),
  );
  const { sample } = data;
  if (
    !sameId(sample.sampleId, original.sampleId) ||
    !sameId(sample.qualityJobId, original.qualityJobId) ||
    !sameId(sample.childId, original.childId) ||
    !sameId(sample.collectionId, original.collectionId) ||
    !matchesInput(sample, original) ||
    sample.revision < original.revision ||
    meta.revision !== sample.revision ||
    !sameId(meta.operationId, request.key)
  )
    throw invalid(true);
  return data;
}
