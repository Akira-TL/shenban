import { WorkspaceError } from "../../child-workspace/session.ts";
import { isGrantReadMeta, isGrantWriteMeta } from "../../grants/api/metadata.ts";
import { sameId } from "../../grants/api/primitives.ts";
import { isObject, isPositiveInteger, isUuid } from "../../member-invitations/primitives.ts";
import { CollectionError, exchange } from "../api.ts";
import { isAccepted, isJob, isPreview } from "./contracts.ts";
import type { AdaptationJob, BuildScope, JobAction, JobTarget, Operation } from "./contracts.ts";

const buildPath = (id: string) => `/api/v1/collections/${id}/build`;
const jobPath = (id: string) => `/api/v1/jobs/${id}`;

export function adaptationStatus(error: unknown): number {
  return error instanceof CollectionError || error instanceof WorkspaceError ? error.status : 0;
}

export function accessLost(error: unknown): boolean {
  return [401, 403, 404, 410].includes(adaptationStatus(error));
}

function invalid(unknown = false): CollectionError {
  return new CollectionError("适配服务响应无法核对，请重新读取。", 0, unknown);
}

function wrongScope(): CollectionError {
  return new CollectionError("适配资料与当前儿童、采集批次或授权不符。", 403);
}

function write(key: string, csrf: string, body: object): RequestInit {
  return {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-CSRF-Token": csrf,
      "Idempotency-Key": key,
    },
    body: JSON.stringify(body),
  };
}

export function sameScope(value: BuildScope, scope: BuildScope): boolean {
  return (
    sameId(value.childId, scope.childId) &&
    sameId(value.collectionId, scope.collectionId) &&
    sameId(value.consentId, scope.consentId)
  );
}

export async function readBuild(scope: BuildScope, signal: AbortSignal) {
  const { data, meta } = await exchange(
    buildPath(scope.collectionId),
    200,
    isPreview,
    isGrantReadMeta,
    signal,
  );
  if (!sameScope(data, scope) || (data.latestJob && !sameScope(data.latestJob, scope)))
    throw wrongScope();
  if (meta.revision !== data.collectionRevision) throw invalid();
  return data;
}

export async function submitBuild(
  scope: BuildScope,
  operation: Operation<"build">,
  csrf: string,
  signal: AbortSignal,
) {
  const { data, meta } = await exchange(
    buildPath(scope.collectionId),
    202,
    isAccepted,
    isGrantWriteMeta,
    signal,
    write(operation.key, csrf, {
      purpose: "recognition_adaptation",
      consentId: scope.consentId,
      expectedRevision: operation.expectedRevision,
    }),
  );
  if (!sameId(meta.operationId, operation.key)) throw invalid(true);
  return data;
}

export async function readAdaptationJob(target: JobTarget, signal: AbortSignal) {
  const { data, meta } = await exchange(jobPath(target.jobId), 200, isJob, isGrantReadMeta, signal);
  if (
    !sameId(data.jobId, target.jobId) ||
    !sameId(data.childId, target.childId) ||
    (target.collectionId !== null && !sameId(data.collectionId, target.collectionId))
  )
    throw wrongScope();
  if (meta.revision !== data.revision) throw invalid();
  return data;
}

interface ProfileActivation {
  readonly childId: string;
  readonly profileId: string;
  readonly revision: number;
  readonly status: string;
  readonly active: boolean;
}

function isProfileActivation(value: unknown): value is ProfileActivation | null {
  return (
    value === null ||
    (isObject(value) &&
      "childId" in value &&
      isUuid(value.childId) &&
      "profileId" in value &&
      isUuid(value.profileId) &&
      "revision" in value &&
      isPositiveInteger(value.revision) &&
      "status" in value &&
      typeof value.status === "string" &&
      "active" in value &&
      typeof value.active === "boolean")
  );
}

export async function readActivation(job: AdaptationJob, signal: AbortSignal): Promise<boolean> {
  if (job.status !== "succeeded" || !job.resultRef) return false;
  try {
    const { data, meta } = await exchange(
      `/api/v1/children/${job.childId}/recognition-profile`,
      200,
      isProfileActivation,
      isGrantReadMeta,
      signal,
    );
    return (
      !!data &&
      data.active &&
      data.status === "ready" &&
      data.revision === meta.revision &&
      sameId(data.childId, job.childId) &&
      sameId(data.profileId, job.resultRef)
    );
  } catch {
    return false;
  }
}

export async function updateAdaptationJob(
  job: AdaptationJob,
  operation: Operation<JobAction>,
  csrf: string,
  signal: AbortSignal,
) {
  const { kind, key, expectedRevision } = operation;
  const { data, meta } = await exchange(
    `${jobPath(job.jobId)}/${kind}`,
    202,
    isJob,
    isGrantWriteMeta,
    signal,
    write(key, csrf, { expectedRevision }),
  );
  if (!sameScope(data, job)) throw wrongScope();
  if (!sameId(meta.operationId, key) || meta.revision !== data.revision) throw invalid(true);
  if (kind === "retry") {
    if (sameId(data.jobId, job.jobId) || !data.parentJobId || !sameId(data.parentJobId, job.jobId))
      throw invalid(true);
  } else if (
    !sameId(data.jobId, job.jobId) ||
    data.revision <= expectedRevision ||
    !["cancelling", "cancelled", "failed"].includes(data.status)
  ) {
    throw invalid(true);
  }
  return data;
}
