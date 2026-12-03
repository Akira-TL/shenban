import { fetchChild } from "../child-context/contracts.ts";
import { readChildMode } from "../child-workspace/session.ts";
import { isList, isPositiveInteger, isUuid, sameId } from "../grants/api/primitives.ts";
import type { SessionMetadata } from "../account/contracts.ts";
import type { DataOrigin } from "../consents/contracts.ts";
import {
  isBuildPreview,
  isCapture,
  isCollection,
  isDirectory,
  isJob,
  isObject,
  isPlans,
  isProof,
  isSample,
  isSampleReceipt,
  isSelection,
  isVoice,
  isVoiceAvailable,
  purpose,
  savedVoice,
} from "./contracts.ts";
import type { BuildPreview, Capture, Collection, Sample, Voice, VoiceJob } from "./contracts.ts";
import { findStandardPreset } from "./presets.ts";

export class VoiceError extends Error {
  constructor(
    message: string,
    readonly status = 0,
  ) {
    super(message);
  }
}

export interface Workspace {
  readonly childId: string;
  readonly nickname: string;
  readonly dataOrigin: DataOrigin;
  readonly session: SessionMetadata;
}

interface Write {
  readonly method: "POST" | "PUT" | "PATCH" | "DELETE";
  readonly workspace: Workspace;
  readonly body?: object | Blob;
  readonly key?: string;
}

export const childPath = (workspace: Workspace) => `/children/${workspace.childId}`;
const collectionPath = (collectionId: string) => `/collections/${collectionId}`;

export function invalid(): VoiceError {
  return new VoiceError("服务返回的儿童、用途或版本无法核对，请重新读取。");
}

export async function readWorkspace(
  explicit: string | null,
  signal: AbortSignal,
): Promise<Workspace | null> {
  const { data, meta } = await readChildMode(signal);
  if (data && explicit && !sameId(data.childId, explicit))
    throw new VoiceError("当前儿童会话已绑定另一位儿童。", 403);
  const child = data ?? (explicit ? await fetchChild(explicit, signal) : null);
  if (!child) return null;
  if (!isUuid(child.childId)) throw invalid();
  return {
    childId: child.childId,
    nickname: child.nickname,
    dataOrigin: child.dataOrigin,
    session: meta,
  };
}

export async function exchange(
  path: string,
  expected: number,
  signal: AbortSignal,
  write?: Write,
  timeoutMs = 15_000,
): Promise<Response> {
  const headers = new Headers({
    Accept: path.endsWith("/voice-previews") ? "audio/wav" : "application/json",
  });
  if (write) {
    headers.set("X-CSRF-Token", write.workspace.session.csrfToken);
    if (write.key) headers.set("Idempotency-Key", write.key);
    if (write.body)
      headers.set("Content-Type", write.body instanceof Blob ? "audio/wav" : "application/json");
  }
  const response = await fetch(`/api/v1${path}`, {
    method: write?.method ?? "GET",
    body:
      write?.body instanceof Blob
        ? write.body
        : write?.body
          ? JSON.stringify(write.body)
          : undefined,
    headers,
    credentials: "same-origin",
    mode: "same-origin",
    cache: "no-store",
    redirect: "error",
    signal: AbortSignal.any([signal, AbortSignal.timeout(timeoutMs)]),
  }).catch((error: unknown) => {
    signal.throwIfAborted();
    if (error instanceof DOMException && error.name === "TimeoutError")
      throw new VoiceError("请求超时，请核对服务记录。");
    throw new VoiceError("暂时无法连接服务，请检查网络后重试。");
  });
  if (response.status !== expected) {
    const value: unknown = await response.json().catch(() => null);
    if (isObject(value) && isObject(value.error) && typeof value.error.message === "string")
      throw new VoiceError(value.error.message, response.status);
    throw new VoiceError("请求暂未得到可核对的结果。", response.status);
  }
  return response;
}

export async function request<T>(
  path: string,
  guard: (value: unknown) => value is T,
  signal: AbortSignal,
  write?: Write,
  expected = 200,
): Promise<T> {
  const reply = await exchange(path, expected, signal, write);
  if (reply.headers.get("content-type")?.split(";")[0] !== "application/json") throw invalid();
  const value: unknown = await reply.json();
  if (
    !isObject(value) ||
    !isObject(value.meta) ||
    typeof value.meta.requestId !== "string" ||
    value.meta.requestId !== reply.headers.get("X-Request-ID") ||
    !guard(value.data)
  )
    throw invalid();
  return value.data;
}

export async function readDirectory(workspace: Workspace, signal: AbortSignal) {
  return directoryForChild(workspace.childId, signal);
}

async function directoryForChild(childId: string, signal: AbortSignal) {
  if (!isUuid(childId)) throw invalid();
  const value = await request(`/children/${childId}/voices`, isDirectory, signal);
  if (!sameId(value.childId, childId)) throw invalid();
  return value;
}

export async function readPlaybackChoice(
  childId: string,
  signal: AbortSignal,
): Promise<Voice | null> {
  const directory = await directoryForChild(childId, signal);
  const selected = directory.selectedVoiceId
    ? savedVoice(directory)
    : findStandardPreset(directory.voices.filter((voice) => voice.kind === "preset"));
  return isVoiceAvailable(selected) ? selected : null;
}

export async function readPlans(workspace: Workspace, signal: AbortSignal) {
  const value = await request(
    childPath(workspace) + "/collection-plans?kind=voice",
    isPlans,
    signal,
  );
  if (!sameId(value.childId, workspace.childId)) throw invalid();
  return value;
}

export async function readDraft(workspace: Workspace, signal: AbortSignal) {
  const guard = (value: unknown): value is readonly Collection[] => isList(value, isCollection);
  const collections = await request(
    childPath(workspace) + "/collections?kind=voice",
    guard,
    signal,
  );
  if (collections.some((item) => !sameId(item.childId, workspace.childId))) throw invalid();
  return collections.find((item) => item.status === "draft");
}

export async function createDraft(
  workspace: Workspace,
  planId: string,
  consentId: string,
  key: string,
  signal: AbortSignal,
) {
  const value = await request(
    childPath(workspace) + "/collections",
    isCollection,
    signal,
    {
      method: "POST",
      workspace,
      key,
      body: { kind: "voice", collectionPlanVersionId: planId, consentId },
    },
    201,
  );
  if (
    value.childId !== workspace.childId ||
    value.collectionPlanVersionId !== planId ||
    value.consentId !== consentId
  )
    throw invalid();
  return value;
}

export async function discardDraft(workspace: Workspace, draft: Collection, signal: AbortSignal) {
  const value = await request(collectionPath(draft.collectionId), isCollection, signal, {
    method: "DELETE",
    workspace,
    key: crypto.randomUUID(),
    body: { expectedRevision: draft.revision },
  });
  if (
    value.childId !== workspace.childId ||
    value.collectionId !== draft.collectionId ||
    value.status !== "discarded"
  )
    throw invalid();
}

export async function readCapture(
  workspace: Workspace,
  id: string,
  signal: AbortSignal,
): Promise<Capture> {
  if (!isUuid(id)) throw invalid();
  const value = await request(collectionPath(id) + "/capture", isCapture, signal);
  if (
    value.collection.childId !== workspace.childId ||
    value.collection.collectionId !== id ||
    value.plan.dataOrigin !== workspace.dataOrigin ||
    value.collection.status !== "draft"
  )
    throw invalid();
  return value;
}

export function submitSample(
  workspace: Workspace,
  draft: Collection,
  body: { itemId: string; attemptId: string; recordingId: string },
  key: string,
  signal: AbortSignal,
) {
  return request(
    collectionPath(draft.collectionId) + "/samples",
    isSampleReceipt,
    signal,
    {
      method: "POST",
      workspace,
      key,
      body,
    },
    202,
  );
}

export async function confirmSample(
  workspace: Workspace,
  sample: Sample,
  previous: Sample | undefined,
  collectionRevision: number,
  key: string,
  signal: AbortSignal,
) {
  const guard = (value: unknown): value is { sample: Sample; collectionRevision: number } =>
    isObject(value) && isSample(value.sample) && isPositiveInteger(value.collectionRevision);
  const value = await request(`/samples/${sample.sampleId}/confirm`, guard, signal, {
    method: "POST",
    workspace,
    key,
    body: {
      expectedRevision: sample.revision,
      expectedCollectionRevision: collectionRevision,
      replacesSampleId: previous?.sampleId,
    },
  });
  if (
    value.sample.childId !== workspace.childId ||
    value.sample.sampleId !== sample.sampleId ||
    value.sample.collectionId !== sample.collectionId ||
    !value.sample.confirmed ||
    ![collectionRevision, collectionRevision + 1].includes(value.collectionRevision)
  )
    throw invalid();
}

export async function removeSample(
  workspace: Workspace,
  sample: Sample,
  reason: string,
  key: string,
  signal: AbortSignal,
) {
  await exchange(`/samples/${sample.sampleId}`, 204, signal, {
    method: "DELETE",
    workspace,
    key,
    body: { expectedRevision: sample.revision, reason },
  });
}

export async function readBuild(workspace: Workspace, capture: Capture, signal: AbortSignal) {
  const result = await request(
    collectionPath(capture.collection.collectionId) + "/voice-build",
    isBuildPreview,
    signal,
  );
  requireMatchingBuild(workspace, capture, result);
  return result;
}

function requireMatchingBuild(
  workspace: Workspace,
  capture: Capture,
  result: BuildPreview | VoiceJob,
) {
  if (
    result.childId !== workspace.childId ||
    result.collectionId !== capture.collection.collectionId ||
    result.consentId !== capture.collection.consentId
  )
    throw invalid();
}

export async function submitBuild(
  workspace: Workspace,
  capture: Capture,
  preview: BuildPreview,
  key: string,
  signal: AbortSignal,
) {
  const accepted = await request(
    collectionPath(preview.collectionId) + "/build",
    (value): value is { jobId: string } => isObject(value) && isUuid(value.jobId),
    signal,
    {
      method: "POST",
      workspace,
      key,
      body: { purpose, consentId: preview.consentId, expectedRevision: preview.collectionRevision },
    },
    202,
  );
  const result = await request(`/jobs/${accepted.jobId}`, isJob, signal);
  requireMatchingBuild(workspace, capture, result);
  if (!sameId(result.jobId, accepted.jobId)) throw invalid();
  return result;
}

export async function command(
  workspace: Workspace,
  capture: Capture,
  job: VoiceJob,
  action: "retry" | "cancel",
  key: string,
  signal: AbortSignal,
) {
  const result = await request(
    `/jobs/${job.jobId}/${action}`,
    isJob,
    signal,
    {
      method: "POST",
      workspace,
      key,
      body: { expectedRevision: job.revision },
    },
    202,
  );
  requireMatchingBuild(workspace, capture, result);
  if (
    action === "cancel"
      ? !sameId(result.jobId, job.jobId)
      : sameId(result.jobId, job.jobId) ||
        !isUuid(result.parentJobId) ||
        !sameId(result.parentJobId, job.jobId)
  )
    throw invalid();
  return result;
}

export async function select(
  workspace: Workspace,
  voice: Voice,
  revision: number,
  signal: AbortSignal,
) {
  const result = await request(childPath(workspace) + "/selected-voice", isSelection, signal, {
    method: "PUT",
    workspace,
    body: {
      voiceId: voice.voiceId,
      voiceVersion: voice.versionId,
      expectedRevision: revision,
    },
  });
  if (
    result.voiceId !== voice.voiceId ||
    result.voiceVersion !== voice.versionId ||
    result.revision < revision ||
    result.revision > revision + 1
  )
    throw invalid();
  return result;
}

export async function toggle(
  workspace: Workspace,
  voice: Voice,
  credential: string,
  enabled: boolean,
  signal: AbortSignal,
) {
  const revision = voice.revision;
  if (voice.kind !== "personal" || revision === undefined || voice.childId !== workspace.childId)
    throw invalid();
  const path = `/voice-profiles/${voice.voiceId}`;
  const proof = await request(path + "/guardian-proof", isProof, signal, {
    method: "POST",
    workspace,
    body: { enabled, credential, expectedRevision: revision },
  });
  signal.throwIfAborted();
  const result = await request(path, isVoice, signal, {
    method: "PATCH",
    workspace,
    body: {
      enabled,
      guardianProofRef: proof.guardianProofRef,
      expectedRevision: revision,
    },
  });
  if (
    result.kind !== "personal" ||
    result.voiceId !== voice.voiceId ||
    result.childId !== workspace.childId ||
    result.versionId !== voice.versionId ||
    result.revision !== revision + Number(voice.enabled !== enabled) ||
    result.enabled !== enabled ||
    (enabled && result.status !== "ready")
  )
    throw invalid();
}

export async function preview(
  workspace: Workspace,
  voice: Voice,
  signal: AbortSignal,
): Promise<Blob> {
  const response = await exchange(
    childPath(workspace) + "/voice-previews",
    200,
    signal,
    {
      method: "POST",
      workspace,
      body: { voiceId: voice.voiceId, voiceVersion: voice.versionId },
    },
    35_000,
  );
  if (response.headers.get("content-type")?.split(";")[0] !== "audio/wav") throw invalid();
  return response.blob();
}
