import { isEmptyGrantMeta, isGrantWriteMeta } from "../grants/api/metadata.ts";
import {
  isList,
  isObject,
  isTimestamp,
  isUuid,
  sameId,
  sameSet,
  unique,
} from "../grants/api/primitives.ts";
import { memberInvitationRequest } from "../member-invitations/http.ts";
import { isImpactSummary, isResourceType } from "./deletion-preview.ts";
import type { ImpactSummary, ResourceType } from "./deletion-preview.ts";

const path = "/deletion-requests";
const secretPattern = /^[A-Za-z0-9_-]{32,128}$/;

interface Availability {
  readonly childId: string;
  readonly resourceTypes: readonly ResourceType[];
  readonly verificationMode: "local_credential" | "unavailable";
}

interface Verification {
  readonly guardianProofRef: string;
  readonly validUntil: string;
}

interface DeletionResult {
  readonly expressionRecords: number;
  readonly expressionSessions: number;
  readonly expressionExports: number;
  readonly recordings: number;
  readonly recordingUploads: number;
  readonly collectionSamples: number;
  readonly adaptationJobs: number;
  readonly profileVersions: number;
  readonly childProfiles: number;
}

interface MediaDisposition {
  readonly recordings: number;
  readonly recordingsDisposed: number;
  readonly uploads: number;
  readonly uploadsDisposed: number;
}

interface ModelDisposition {
  readonly jobs: number;
  readonly jobsDisposed: number;
  readonly profiles: number;
}

interface ChildDisposition {
  readonly avatarAssets: number;
  readonly avatarAssetsDisposed: number;
  readonly profileDisposed: boolean;
}

export interface DeletionJob {
  readonly jobId: string;
  readonly childId: string;
  readonly kind: "deletion";
  readonly resourceTypes: readonly ResourceType[];
  readonly status: "queued" | "succeeded" | "failed";
  readonly progress: null;
  readonly revision: number;
  readonly result: DeletionResult | null;
  readonly mediaDisposition: MediaDisposition | null;
  readonly modelDisposition: ModelDisposition | null;
  readonly childDisposition: ChildDisposition | null;
  readonly errorCode: string | null;
  readonly createdAt: string;
  readonly updatedAt: string;
}

interface Receipt {
  readonly job: DeletionJob;
  readonly impactSummary: ImpactSummary;
}

export interface RequestScope {
  readonly childId: string;
  readonly csrfToken: string;
  readonly resourceTypes: readonly ResourceType[];
}

function fields<Key extends string>(
  value: unknown,
  keys: readonly Key[],
): value is Record<Key, unknown> {
  return (
    isObject(value) &&
    Object.keys(value).length === keys.length &&
    keys.every((key) => Object.hasOwn(value, key))
  );
}

function count(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

function isAvailability(value: unknown): value is Availability {
  return (
    fields(value, ["childId", "resourceTypes", "verificationMode"]) &&
    isUuid(value.childId) &&
    isList(value.resourceTypes, isResourceType) &&
    unique(value.resourceTypes) &&
    (value.verificationMode === "local_credential" || value.verificationMode === "unavailable") &&
    (value.verificationMode === "local_credential") === value.resourceTypes.length > 0
  );
}

function isVerification(value: unknown): value is Verification {
  return (
    fields(value, ["guardianProofRef", "validUntil"]) &&
    typeof value.guardianProofRef === "string" &&
    secretPattern.test(value.guardianProofRef) &&
    isTimestamp(value.validUntil)
  );
}

function isResult(value: unknown): value is DeletionResult {
  const keys = [
    "expressionRecords",
    "expressionSessions",
    "expressionExports",
    "recordings",
    "recordingUploads",
    "collectionSamples",
    "adaptationJobs",
    "profileVersions",
    "childProfiles",
  ] as const;
  return fields(value, keys) && keys.every((key) => count(value[key]));
}

function isMediaDisposition(value: unknown): value is MediaDisposition {
  return (
    fields(value, ["recordings", "recordingsDisposed", "uploads", "uploadsDisposed"]) &&
    count(value.recordings) &&
    count(value.recordingsDisposed) &&
    value.recordingsDisposed <= value.recordings &&
    count(value.uploads) &&
    count(value.uploadsDisposed) &&
    value.uploadsDisposed <= value.uploads
  );
}

function isModelDisposition(value: unknown): value is ModelDisposition {
  return (
    fields(value, ["jobs", "jobsDisposed", "profiles"]) &&
    count(value.jobs) &&
    count(value.jobsDisposed) &&
    value.jobsDisposed <= value.jobs &&
    count(value.profiles) &&
    value.profiles <= value.jobs
  );
}

function isChildDisposition(value: unknown): value is ChildDisposition {
  return (
    fields(value, ["avatarAssets", "avatarAssetsDisposed", "profileDisposed"]) &&
    count(value.avatarAssets) &&
    count(value.avatarAssetsDisposed) &&
    value.avatarAssetsDisposed <= value.avatarAssets &&
    typeof value.profileDisposed === "boolean"
  );
}

function isJob(value: unknown): value is DeletionJob {
  if (
    !fields(value, [
      "jobId",
      "childId",
      "kind",
      "resourceTypes",
      "status",
      "progress",
      "revision",
      "result",
      "mediaDisposition",
      "modelDisposition",
      "childDisposition",
      "errorCode",
      "createdAt",
      "updatedAt",
    ])
  )
    return false;
  return (
    isUuid(value.jobId) &&
    isUuid(value.childId) &&
    value.kind === "deletion" &&
    isList(value.resourceTypes, isResourceType) &&
    value.resourceTypes.length > 0 &&
    unique(value.resourceTypes) &&
    (value.resourceTypes.some((scope) => scope === "recordings" || scope === "child_profile")
      ? isMediaDisposition(value.mediaDisposition)
      : value.mediaDisposition === null) &&
    (value.resourceTypes.some(
      (scope) =>
        scope === "recordings" || scope === "recognition_profiles" || scope === "child_profile",
    )
      ? isModelDisposition(value.modelDisposition)
      : value.modelDisposition === null) &&
    (value.resourceTypes.includes("child_profile")
      ? isChildDisposition(value.childDisposition)
      : value.childDisposition === null) &&
    count(value.revision) &&
    value.revision > 0 &&
    value.progress === null &&
    isTimestamp(value.createdAt) &&
    isTimestamp(value.updatedAt) &&
    (value.status === "succeeded"
      ? isResult(value.result) && value.errorCode === null
      : value.result === null &&
        (value.status === "queued"
          ? value.errorCode === null
          : value.status === "failed" &&
            typeof value.errorCode === "string" &&
            value.errorCode.length > 0))
  );
}

function isReceipt(value: unknown): value is Receipt {
  return (
    fields(value, ["job", "impactSummary"]) &&
    isJob(value.job) &&
    isImpactSummary(value.impactSummary)
  );
}

function headers(csrfToken: string): Headers {
  return new Headers({ "Content-Type": "application/json", "X-CSRF-Token": csrfToken });
}

export async function deletionAvailability(
  childId: string,
  signal: AbortSignal,
): Promise<Availability> {
  const { data } = await memberInvitationRequest(
    `${path}/availability?${new URLSearchParams({ childId })}`,
    isAvailability,
    new Headers(),
    signal,
    undefined,
    { metaGuard: isEmptyGrantMeta },
  );
  if (!sameId(data.childId, childId)) throw new Error("当前儿童不符。");
  return data;
}

export async function latestDeletion(
  childId: string,
  signal: AbortSignal,
): Promise<DeletionJob | null> {
  const { data } = await memberInvitationRequest(
    `${path}/latest?${new URLSearchParams({ childId })}`,
    (value): value is Receipt | null => value === null || isReceipt(value),
    new Headers(),
    signal,
    undefined,
    { metaGuard: isEmptyGrantMeta },
  );
  if (data && !sameId(data.job.childId, childId)) throw new Error("当前儿童不符。");
  return data?.job ?? null;
}

export async function verifyDeletion(
  scope: RequestScope,
  credential: string,
  signal: AbortSignal,
): Promise<string> {
  const { childId, resourceTypes, csrfToken } = scope;
  const reply = await memberInvitationRequest(
    `${path}/verification`,
    isVerification,
    headers(csrfToken),
    signal,
    { childId, resourceTypes, credential },
    { metaGuard: isEmptyGrantMeta },
  );
  if (Date.parse(reply.data.validUntil) <= Date.parse(reply.meta.serverTime))
    throw new Error("核验已过期。");
  return reply.data.guardianProofRef;
}

export async function submitDeletion(
  scope: RequestScope,
  reason: string,
  guardianProofRef: string,
  operationId: string,
  signal: AbortSignal,
): Promise<DeletionJob> {
  const { childId, resourceTypes, csrfToken } = scope;
  const signed = headers(csrfToken);
  signed.set("Idempotency-Key", operationId);
  const { data, meta } = await memberInvitationRequest(
    path,
    isReceipt,
    signed,
    signal,
    { childId, resourceTypes, reason, guardianProofRef },
    { expectedStatus: 202, metaGuard: isGrantWriteMeta },
  );
  if (
    !sameId(data.job.childId, childId) ||
    !sameSet(data.job.resourceTypes, resourceTypes) ||
    meta.operationId !== operationId ||
    meta.revision !== data.job.revision
  )
    throw new Error("受理回执不匹配。");
  return data.job;
}

export async function findDeletion(
  childId: string,
  key: string,
  signal: AbortSignal,
): Promise<DeletionJob> {
  const { data, meta } = await memberInvitationRequest(
    `${path}/operations/${encodeURIComponent(key)}?${new URLSearchParams({ childId })}`,
    isReceipt,
    new Headers(),
    signal,
    undefined,
    { metaGuard: isGrantWriteMeta },
  );
  if (
    !sameId(data.job.childId, childId) ||
    meta.operationId !== key ||
    meta.revision !== data.job.revision
  )
    throw new Error("申请回执不匹配。");
  return data.job;
}
