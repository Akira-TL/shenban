import { readChildMode } from "../child-workspace/session.ts";
import { fetchChild } from "../child-context/contracts.ts";
import { isEmptyGrantMeta, isGrantReadMeta, isGrantReply } from "../grants/api/metadata.ts";
import { isUuid, noLaterThan, sameId } from "../grants/api/primitives.ts";
import type { ApiMeta } from "../member-invitations/contracts.ts";
import {
  isAccepted,
  isAssessmentContext,
  isContext,
  isJob,
  isReservation,
  RecordingError,
  uploadCeilings,
} from "./contracts.ts";
import type {
  AssessmentRecordingRef,
  PracticeRecordingRef,
  RecordingPurpose,
  RecordingScope,
  Reservation,
  UploadContext,
  UploadScope,
} from "./contracts.ts";

const base = "/api/v1/recordings/uploads";
const invalid = () => new RecordingError("录音服务返回的对象、版本或内容不完整，请重新核对。");
const wavHeaderBytes = 44;
const bytesPerFrame = 2;
const framesPerMs = 16;

interface ExchangeOptions {
  readonly method?: "GET" | "POST" | "PUT" | "DELETE";
  readonly csrf?: string;
  readonly body?: Blob | string;
  readonly key?: string;
  readonly timeoutMs?: number;
  readonly orgId?: string;
}

async function exchange(
  url: string,
  status: number,
  signal: AbortSignal,
  { method = "GET", csrf, body, key, timeoutMs = 15_000, orgId }: ExchangeOptions = {},
): Promise<Response> {
  signal.throwIfAborted();
  const headers = new Headers({ Accept: "application/json" });
  if (orgId !== undefined) {
    if (!isUuid(orgId)) throw invalid();
    headers.set("X-Organization-ID", orgId);
  }
  if (method !== "GET") {
    if (!csrf || !/^[\x21-\x7e]{1,4096}$/.test(csrf)) throw invalid();
    headers.set("X-CSRF-Token", csrf);
  }
  if (key) headers.set("Idempotency-Key", key);
  if (body !== undefined)
    headers.set("Content-Type", body instanceof Blob ? "audio/wav" : "application/json");
  const response = await fetch(url, {
    method,
    body,
    headers,
    credentials: "same-origin",
    mode: "same-origin",
    cache: "no-store",
    redirect: "error",
    keepalive: method === "DELETE",
    signal: AbortSignal.any([signal, AbortSignal.timeout(timeoutMs)]),
  });
  if (response.redirected) throw invalid();
  if (response.status !== status) {
    const errors: Readonly<Record<number, string>> = {
      401: "会话已失效，请重新进入儿童工作区。",
      403: "当前孩子或用途的录音授权已不可用。",
      404: "当前录音对象或任务不可读取。",
      409: "服务端状态已变化，请核对原任务。",
      410: "这次录音上传已到期。",
      413: "录音超过允许的大小。",
      415: "录音格式无法处理。",
      422: "录音内容、时长或摘要未通过校验。",
      429: "录音请求过于频繁，请稍后再试。",
      503: "录音用途、保留配置或处理服务暂不可用。",
    };
    throw new RecordingError(
      errors[response.status] ?? "录音服务未返回预期结果。",
      response.status,
    );
  }
  return response;
}

function organization(scope: UploadScope): string | undefined {
  return "assessment" in scope ? scope.assessment.orgId : undefined;
}

async function envelope<T, M extends ApiMeta>(
  response: Response,
  guard: (value: unknown) => value is T,
  meta: (value: unknown) => value is M,
) {
  if (
    response.headers.get("Content-Type")?.split(";")[0]?.trim().toLowerCase() !== "application/json"
  )
    throw invalid();
  const value: unknown = await response.json();
  if (
    !isGrantReply(value, guard, meta) ||
    response.headers.get("X-Request-ID") !== value.meta.requestId
  )
    throw invalid();
  return value;
}

export async function recordingScope(
  childId: string,
  signal: AbortSignal,
  purpose: RecordingPurpose = "service",
): Promise<RecordingScope> {
  if (!isUuid(childId)) throw new RecordingError("请先选择当前儿童。", 403);
  const workspace = await readChildMode(signal);
  const child = workspace.data ?? (await fetchChild(childId, signal));
  if (!sameId(child.childId, childId))
    throw new RecordingError("请由监护人进入这个孩子的儿童工作区。", 403);
  const expression = purpose === "service";
  if (expression && !child.capabilities.includes("expression.audio"))
    throw new RecordingError("当前孩子尚未启用录音，可以打字或使用快捷短语。", 403);
  const path = `/api/v1/children/${childId}/recording-upload-context?purpose=${purpose}`;
  const reply = await envelope(await exchange(path, 200, signal), isContext, isEmptyGrantMeta);
  const context = reply.data;
  if (!sameId(context.childId, childId) || context.purpose !== purpose) throw invalid();
  if (!context.available || context.fixtureOnly)
    throw new RecordingError(
      context.reason ??
        (expression
          ? "当前尚未开放麦克风采集。可以继续打字或使用快捷短语。"
          : "当前尚未开放跟读录音，可以稍后采集。"),
      403,
    );
  const checked = await readChildMode(signal);
  if (
    (checked.data === null) !== (workspace.data === null) ||
    (checked.data &&
      (!sameId(checked.data.childId, childId) ||
        checked.data.dataOrigin !== child.dataOrigin ||
        (expression && !checked.data.capabilities.includes("expression.audio")))) ||
    !sameId(checked.meta.sessionId, workspace.meta.sessionId)
  )
    throw new RecordingError("核验期间儿童会话已变化。", 403);
  const expires =
    Date.parse(checked.meta.sessionExpiresAt) -
    Math.max(Date.parse(checked.meta.serverTime), Date.parse(reply.meta.serverTime));
  if (expires <= 0) throw new RecordingError("儿童会话已到期。", 401);
  return {
    childId,
    sessionId: checked.meta.sessionId,
    csrf: checked.meta.csrfToken,
    context,
    origin: child.dataOrigin,
    expires: performance.now() + expires,
  };
}

export async function readAssessmentRecordingContext(
  assessment: AssessmentRecordingRef,
  childId: string,
  signal: AbortSignal,
) {
  const { orgId, assessmentId, questionId } = assessment;
  if (![orgId, assessmentId, questionId, childId].every(isUuid)) throw invalid();
  const path = `/api/v1/assessments/${assessmentId}/questions/${questionId}/recording-context`;
  const reply = await envelope(
    await exchange(path, 200, signal, { orgId }),
    isAssessmentContext,
    isEmptyGrantMeta,
  );
  if (!sameId(reply.data.childId, childId)) throw invalid();
  return reply;
}

export interface UploadPayload {
  readonly wav: Blob;
  readonly durationMs: number;
  readonly sha256: string;
}

export function uploadDurationLimit(context: UploadContext): number {
  const frames = Math.floor((context.maxBytes - wavHeaderBytes) / bytesPerFrame);
  return Math.min(context.maxDurationMs, frames / framesPerMs);
}

export function fitsUploadLimits(wav: Blob, context: UploadContext): boolean {
  const frames = (wav.size - wavHeaderBytes) / bytesPerFrame;
  const durationMs = frames / framesPerMs;
  return (
    wav.type === context.mime &&
    Number.isInteger(frames) &&
    durationMs >= context.minDurationMs &&
    durationMs <= uploadDurationLimit(context)
  );
}

export async function prepareUpload(
  wav: Blob,
  scope: UploadScope,
  signal?: AbortSignal,
): Promise<UploadPayload> {
  signal?.throwIfAborted();
  if (!fitsUploadLimits(wav, scope.context))
    throw new RecordingError("录音不符合当前服务的时长或大小要求，请重新录制。");
  const bytes = await wav.arrayBuffer();
  signal?.throwIfAborted();
  const header = new DataView(bytes);
  if (
    header.getUint32(0) !== 0x52494646 ||
    header.getUint32(4, true) !== wav.size - 8 ||
    header.getUint32(8) !== 0x57415645 ||
    header.getUint32(12) !== 0x666d7420 ||
    header.getUint32(16, true) !== 16 ||
    header.getUint16(20, true) !== 1 ||
    header.getUint16(22, true) !== 1 ||
    header.getUint32(24, true) !== 16000 ||
    header.getUint32(28, true) !== 32000 ||
    header.getUint16(32, true) !== 2 ||
    header.getUint16(34, true) !== 16 ||
    header.getUint32(36) !== 0x64617461 ||
    header.getUint32(40, true) !== wav.size - wavHeaderBytes
  )
    throw new RecordingError("录音格式无效，请重新录制。");
  if (!new Uint8Array(bytes, wavHeaderBytes).some((sample) => sample !== 0))
    throw new RecordingError("本段录音只有静音，请重新录制。");
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  signal?.throwIfAborted();
  return {
    wav,
    durationMs: Math.round((wav.size - wavHeaderBytes) / (bytesPerFrame * framesPerMs)),
    sha256: Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join(
      "",
    ),
  };
}

export async function reserveUpload(
  scope: UploadScope,
  clip: UploadPayload,
  key: string,
  signal: AbortSignal,
  practice?: PracticeRecordingRef,
) {
  const assessment = "assessment" in scope ? scope.assessment : undefined;
  if (assessment && (practice || scope.context.purpose !== "service")) throw invalid();
  const body = {
    childId: scope.childId,
    purpose: scope.context.purpose,
    consentId: scope.context.consentId,
    mime: scope.context.mime,
    byteSize: clip.wav.size,
    expectedDurationMs: clip.durationMs,
    sha256: clip.sha256,
    practice,
    assessment,
  };
  const reply = await envelope(
    await exchange(base, 201, signal, {
      method: "POST",
      csrf: scope.csrf,
      body: JSON.stringify(body),
      key,
      orgId: organization(scope),
    }),
    isReservation,
    isEmptyGrantMeta,
  );
  if (noLaterThan(reply.data.expiresAt, reply.meta.serverTime))
    throw new RecordingError("录音预留已到期。", 410);
  return reply.data;
}

export async function putUpload(
  scope: UploadScope,
  item: Reservation,
  wav: Blob,
  signal: AbortSignal,
) {
  if (!isReservation(item)) throw invalid();
  let timeoutMs: number | undefined;
  if (wav.size > uploadCeilings.service.maxBytes) {
    if ("assessment" in scope) timeoutMs = 60_000;
    else if (scope.context.purpose === "recognition_adaptation") timeoutMs = 30_000;
  }
  await exchange(item.uploadUrl, 204, signal, {
    method: "PUT",
    csrf: scope.csrf,
    body: wav,
    timeoutMs,
    orgId: organization(scope),
  });
}

export async function completeUpload(
  scope: UploadScope,
  id: string,
  sha256: string,
  key: string,
  signal: AbortSignal,
) {
  if (!isUuid(id)) throw invalid();
  const reply = await envelope(
    await exchange(`${base}/${id}/complete`, 202, signal, {
      method: "POST",
      csrf: scope.csrf,
      body: JSON.stringify({ sha256 }),
      key,
      orgId: organization(scope),
    }),
    isAccepted,
    isEmptyGrantMeta,
  );
  return reply.data.jobId;
}

export async function readProcessingJob(
  scope: UploadScope,
  upload: string,
  id: string,
  signal: AbortSignal,
) {
  if (!isUuid(id) || !isUuid(upload)) throw invalid();
  const reply = await envelope(
    await exchange(`/api/v1/jobs/${id}`, 200, signal, { orgId: organization(scope) }),
    isJob,
    isGrantReadMeta,
  );
  const job = reply.data;
  if (
    !sameId(job.jobId, id) ||
    !sameId(job.childId, scope.childId) ||
    !sameId(job.inputSnapshot.uploadId, upload) ||
    job.inputSnapshot.purpose !== scope.context.purpose ||
    ("origin" in scope && job.dataOrigin !== scope.origin) ||
    reply.meta.revision !== job.revision ||
    !noLaterThan(job.updatedAt, reply.meta.serverTime)
  )
    throw invalid();
  return job;
}

export async function cancelUpload(scope: UploadScope, upload: string, signal: AbortSignal) {
  if (!isUuid(upload)) throw invalid();
  await exchange(`${base}/${upload}`, 204, signal, {
    method: "DELETE",
    csrf: scope.csrf,
    orgId: organization(scope),
  });
}
