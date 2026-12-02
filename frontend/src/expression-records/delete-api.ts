import { readRequest } from "../grants/api/http.ts";
import { writeHeaders } from "../grants/api/input.ts";
import { isGrantReadMeta, isGrantReply, isGrantWriteMeta } from "../grants/api/metadata.ts";
import { sameId } from "../grants/api/primitives.ts";
import {
  isObject,
  isPositiveInteger,
  isTimestamp,
  isUuid,
} from "../member-invitations/primitives.ts";
import { RecordsError } from "./api.ts";
import type { ExpressionRecord } from "./api.ts";

export interface DeletionOperation {
  readonly key: string;
  readonly reason: string;
  readonly expectedRevision: number;
}

interface DeletionAcceptance {
  readonly deletionJobId: string;
}

interface DeletionJob {
  readonly jobId: string;
  readonly childId: string;
  readonly createdBy: string;
  readonly kind: "deletion";
  readonly inputSnapshot: {
    readonly action: "expression_record_removal";
    readonly recordId: string;
    readonly expectedRevision: number;
  };
  readonly status: "succeeded";
  readonly resultRef: string;
  readonly invalidatedExports: number;
  readonly createdAt: string;
  readonly updatedAt: string;
  readonly revision: 1;
}

function isAcceptance(value: unknown): value is DeletionAcceptance {
  return isObject(value) && "deletionJobId" in value && isUuid(value.deletionJobId);
}

function isDeletionJob(value: unknown): value is DeletionJob {
  if (!isObject(value)) return false;
  const job: Partial<Record<keyof DeletionJob, unknown>> = value;
  const input = job.inputSnapshot;
  return (
    isUuid(job.jobId) &&
    isUuid(job.childId) &&
    isUuid(job.createdBy) &&
    job.kind === "deletion" &&
    job.status === "succeeded" &&
    isUuid(job.resultRef) &&
    job.revision === 1 &&
    typeof job.invalidatedExports === "number" &&
    Number.isSafeInteger(job.invalidatedExports) &&
    job.invalidatedExports >= 0 &&
    isTimestamp(job.createdAt) &&
    isTimestamp(job.updatedAt) &&
    isObject(input) &&
    "action" in input &&
    input.action === "expression_record_removal" &&
    "recordId" in input &&
    isUuid(input.recordId) &&
    "expectedRevision" in input &&
    isPositiveInteger(input.expectedRevision)
  );
}

function unverifiedAcceptance(): RecordsError {
  return new RecordsError("尚未收到可核对的删除回执。", 0, true);
}

export async function requestRecordDeletion(
  recordId: string,
  operation: DeletionOperation,
  csrf: string,
  signal: AbortSignal,
): Promise<string> {
  const headers = writeHeaders(operation.key, csrf);
  const combined = AbortSignal.any([signal, AbortSignal.timeout(15_000)]);
  let response: Response;
  try {
    response = await fetch(`/api/v1/expression-records/${encodeURIComponent(recordId)}`, {
      method: "DELETE",
      headers,
      body: JSON.stringify({
        reason: operation.reason,
        expectedRevision: operation.expectedRevision,
      }),
      signal: combined,
      credentials: "same-origin",
      mode: "same-origin",
      cache: "no-store",
      redirect: "error",
    });
    combined.throwIfAborted();
  } catch {
    throw unverifiedAcceptance();
  }
  if (!response.ok) {
    void response.body?.cancel().catch(() => {});
    const uncertain = response.status >= 500 || response.status === 408;
    throw new RecordsError("删除请求未返回回执。", response.status, uncertain);
  }
  const mime = response.headers.get("Content-Type")?.split(";", 1)[0]?.trim().toLowerCase();
  if (response.status !== 202 || response.redirected || mime !== "application/json") {
    void response.body?.cancel().catch(() => {});
    throw unverifiedAcceptance();
  }
  const value: unknown = await response.json().catch(() => null);
  const requestId = response.headers.get("X-Request-ID");
  if (
    combined.aborted ||
    !isGrantReply(value, isAcceptance, isGrantWriteMeta) ||
    (requestId !== null && value.meta.requestId !== requestId) ||
    value.meta.revision !== 1 ||
    !sameId(value.meta.operationId, operation.key)
  )
    throw unverifiedAcceptance();
  return value.data.deletionJobId;
}

export async function verifyRecordDeletion(
  jobId: string,
  record: ExpressionRecord,
  requesterId: string,
  signal: AbortSignal,
): Promise<void> {
  const { data, meta } = await readRequest(
    `/jobs/${encodeURIComponent(jobId)}`,
    isDeletionJob,
    isGrantReadMeta,
    signal,
  );
  if (
    meta.revision !== data.revision ||
    !sameId(data.jobId, jobId) ||
    !sameId(data.childId, record.childId) ||
    !sameId(data.createdBy, requesterId) ||
    !sameId(data.inputSnapshot.recordId, record.recordId) ||
    data.inputSnapshot.expectedRevision !== record.revision ||
    !sameId(data.resultRef, record.recordId)
  )
    throw new RecordsError("返回的删除结果无法核对。");
}
