import { consentRequest, invalidConsentResponse } from "../../../consents/http.ts";
import { isObject, isUuid } from "../../../member-invitations/primitives.ts";
import type { FamilyScope } from "../../flow/state.ts";

type Owner = Pick<FamilyScope, "childId" | "userId">;

export interface StopCounts {
  readonly confirmedCount: number;
  readonly pendingCount: number;
}

export interface ImpactJob {
  readonly jobId: string;
  readonly childId: string;
  readonly createdBy: string;
  readonly inputSnapshot: { readonly consentId: string; readonly purpose: "service" };
  readonly devicePlaybackStops?: StopCounts | null;
  readonly deviceRecordingStops?: StopCounts | null;
}

function nonnegative(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

function isStopCounts(value: unknown): value is StopCounts {
  return (
    isObject(value) &&
    "confirmedCount" in value &&
    nonnegative(value.confirmedCount) &&
    "pendingCount" in value &&
    nonnegative(value.pendingCount)
  );
}

function isImpactJob(value: unknown): value is ImpactJob {
  return (
    isObject(value) &&
    "jobId" in value &&
    isUuid(value.jobId) &&
    "childId" in value &&
    isUuid(value.childId) &&
    "createdBy" in value &&
    isUuid(value.createdBy) &&
    "inputSnapshot" in value &&
    isObject(value.inputSnapshot) &&
    "consentId" in value.inputSnapshot &&
    isUuid(value.inputSnapshot.consentId) &&
    "purpose" in value.inputSnapshot &&
    value.inputSnapshot.purpose === "service" &&
    (!("devicePlaybackStops" in value) ||
      value.devicePlaybackStops === null ||
      isStopCounts(value.devicePlaybackStops)) &&
    (!("deviceRecordingStops" in value) ||
      value.deviceRecordingStops === null ||
      isStopCounts(value.deviceRecordingStops))
  );
}

function isLatestJob(value: unknown): value is ImpactJob | null {
  return value === null || isImpactJob(value);
}

function matches(job: ImpactJob, owner: Owner, consentId: string | null): boolean {
  return (
    job.childId === owner.childId &&
    job.createdBy === owner.userId &&
    (consentId === null || job.inputSnapshot.consentId === consentId)
  );
}

export async function readImpactJob(
  owner: Owner,
  consentId: string,
  jobId: string,
  signal: AbortSignal,
): Promise<ImpactJob> {
  const reply = await consentRequest(`/jobs/${encodeURIComponent(jobId)}`, isImpactJob, signal);
  if (reply.data.jobId !== jobId || !matches(reply.data, owner, consentId))
    throw invalidConsentResponse(reply);
  return reply.data;
}

export async function readLatestServiceWithdrawal(
  owner: Owner,
  consentId: string | null,
  signal: AbortSignal,
): Promise<ImpactJob | null> {
  const query = consentId === null ? "" : `?${new URLSearchParams({ consentId })}`;
  const path = `/children/${encodeURIComponent(owner.childId)}/service-withdrawals/latest${query}`;
  const reply = await consentRequest(path, isLatestJob, signal);
  if (reply.data !== null && !matches(reply.data, owner, consentId))
    throw invalidConsentResponse(reply);
  return reply.data;
}
