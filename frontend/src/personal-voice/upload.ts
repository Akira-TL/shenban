import { RECORDING_RATE } from "../audio/wav.ts";
import { isPositiveInteger, isTimestamp, isUuid } from "../grants/api/primitives.ts";
import { childPath, exchange, invalid, request, submitSample, VoiceError } from "./api.ts";
import type { Workspace } from "./api.ts";
import { isObject, purpose } from "./contracts.ts";
import type { Collection, SampleReceipt } from "./contracts.ts";

const uploads = "/recordings/uploads";
const bytesPerMs = (RECORDING_RATE * 2) / 1000;
const header = 44;
const maxMs = 30_000;

export interface UploadContext {
  readonly childId: string;
  readonly purpose: typeof purpose;
  readonly consentId: string;
  readonly available: boolean;
  readonly fixtureOnly: boolean;
  readonly reason: string | null;
  readonly mime: "audio/wav";
  readonly maxBytes: number;
  readonly minDurationMs: number;
  readonly maxDurationMs: number;
  readonly sampleRate: number;
  readonly channels: 1;
}

interface Reservation {
  readonly uploadId: string;
  readonly uploadUrl: string;
  readonly expiresAt: string;
}

interface ProcessingJob {
  readonly jobId: string;
  readonly childId: string;
  readonly kind: "recording_processing";
  readonly status: "queued" | "running" | "succeeded" | "failed" | "cancelled";
  readonly resultRef: string | null;
  readonly inputSnapshot: { readonly uploadId: string; readonly purpose: typeof purpose };
}

function isContext(value: unknown): value is UploadContext {
  return (
    isObject(value) &&
    isUuid(value.childId) &&
    value.purpose === purpose &&
    isUuid(value.consentId) &&
    typeof value.available === "boolean" &&
    typeof value.fixtureOnly === "boolean" &&
    (value.reason === null || typeof value.reason === "string") &&
    value.mime === "audio/wav" &&
    isPositiveInteger(value.maxBytes) &&
    value.maxBytes <= header + maxMs * bytesPerMs &&
    isPositiveInteger(value.minDurationMs) &&
    value.minDurationMs >= 100 &&
    isPositiveInteger(value.maxDurationMs) &&
    value.maxDurationMs >= value.minDurationMs &&
    value.maxDurationMs <= maxMs &&
    isPositiveInteger(value.sampleRate) &&
    value.channels === 1
  );
}

function isReservation(value: unknown): value is Reservation {
  return (
    isObject(value) &&
    isUuid(value.uploadId) &&
    value.uploadUrl === `/api/v1${uploads}/${value.uploadId}/content` &&
    isTimestamp(value.expiresAt)
  );
}

function isAccepted(value: unknown): value is { jobId: string } {
  return isObject(value) && isUuid(value.jobId);
}

function isProcessing(value: unknown): value is ProcessingJob {
  return (
    isObject(value) &&
    isUuid(value.jobId) &&
    isUuid(value.childId) &&
    value.kind === "recording_processing" &&
    isObject(value.inputSnapshot) &&
    value.inputSnapshot.purpose === purpose &&
    isUuid(value.inputSnapshot.uploadId) &&
    (value.status === "succeeded"
      ? isUuid(value.resultRef)
      : value.resultRef === null &&
        (value.status === "queued" ||
          value.status === "running" ||
          value.status === "failed" ||
          value.status === "cancelled"))
  );
}

export async function uploadContext(workspace: Workspace, draft: Collection, signal: AbortSignal) {
  const value = await request(
    childPath(workspace) + "/recording-upload-context?purpose=" + purpose,
    isContext,
    signal,
  );
  if (value.childId !== workspace.childId || value.consentId !== draft.consentId) throw invalid();
  if (!value.available || value.fixtureOnly)
    throw new VoiceError(value.reason ?? "当前没有声线录音采集许可。");
  if (value.sampleRate !== RECORDING_RATE)
    throw new VoiceError("当前录音编码不能提供获准声线服务要求的采样率。");
  return value;
}

export function durationLimit(context: UploadContext): number {
  return Math.min(context.maxDurationMs, Math.floor((context.maxBytes - header) / bytesPerMs));
}

export function delay(milliseconds: number, signal: AbortSignal): Promise<void> {
  signal.throwIfAborted();
  return new Promise((resolve, reject) => {
    const aborted = () => {
      clearTimeout(timer);
      reject(signal.reason);
    };
    const timer = setTimeout(() => {
      signal.removeEventListener("abort", aborted);
      resolve();
    }, milliseconds);
    signal.addEventListener("abort", aborted, { once: true });
  });
}

export class SampleUpload {
  private readonly reserveKey = crypto.randomUUID();
  private readonly completeKey = crypto.randomUUID();
  private readonly submitKey = crypto.randomUUID();
  private readonly attemptId = crypto.randomUUID();
  private checksum: string | undefined;
  private reserved: Reservation | undefined;
  private wroteAudio = false;
  private completing = false;
  private jobId: string | undefined;
  private recordingId: string | undefined;

  constructor(
    readonly itemId: string,
    private readonly blob: Blob,
  ) {}

  async publish(
    workspace: Workspace,
    collection: Collection,
    context: UploadContext,
    signal: AbortSignal,
  ): Promise<SampleReceipt> {
    const framesBytes = this.blob.size - header;
    const durationMs = Math.round(framesBytes / bytesPerMs);
    if (
      this.blob.type !== context.mime ||
      durationMs < context.minDurationMs ||
      durationMs > durationLimit(context) ||
      framesBytes % 2 !== 0
    )
      throw new VoiceError("这段录音没有有效声音，或时长超出采集范围。请重新录音。", 422);
    if (this.checksum === undefined) {
      const buffer = new Uint8Array(await this.blob.arrayBuffer());
      if (!buffer.subarray(header).some((byte) => byte !== 0))
        throw new VoiceError("这段录音没有有效声音，请重新录音。", 422);
      const digest = await crypto.subtle.digest("SHA-256", buffer);
      this.checksum = Array.from(new Uint8Array(digest), (byte) =>
        byte.toString(16).padStart(2, "0"),
      ).join("");
    }
    const sha256 = this.checksum;
    this.reserved ??= await request(
      uploads,
      isReservation,
      signal,
      {
        method: "POST",
        workspace,
        key: this.reserveKey,
        body: {
          childId: workspace.childId,
          purpose,
          consentId: collection.consentId,
          mime: context.mime,
          byteSize: this.blob.size,
          expectedDurationMs: durationMs,
          sha256,
        },
      },
      201,
    );
    const path = `${uploads}/${this.reserved.uploadId}`;
    if (!this.wroteAudio) {
      await exchange(path + "/content", 204, signal, { method: "PUT", workspace, body: this.blob });
      this.wroteAudio = true;
    }
    if (!this.jobId) {
      this.completing = true;
      const data = await request(
        path + "/complete",
        isAccepted,
        signal,
        {
          method: "POST",
          workspace,
          key: this.completeKey,
          body: { sha256 },
        },
        202,
      );
      this.jobId = data.jobId;
    }
    this.recordingId ??= await this.waitForRecording(workspace, signal);
    return submitSample(
      workspace,
      collection,
      {
        itemId: this.itemId,
        attemptId: this.attemptId,
        recordingId: this.recordingId,
      },
      this.submitKey,
      signal,
    );
  }

  private async waitForRecording(workspace: Workspace, signal: AbortSignal): Promise<string> {
    if (!this.reserved || !this.jobId) throw invalid();
    const uploadId = this.reserved.uploadId;
    const until = performance.now() + 25_000;
    do {
      const value: ProcessingJob = await request(`/jobs/${this.jobId}`, isProcessing, signal);
      if (
        value.childId !== workspace.childId ||
        value.jobId !== this.jobId ||
        value.inputSnapshot.uploadId !== uploadId
      )
        throw invalid();
      if (value.resultRef) return value.resultRef;
      if (value.status === "cancelled" || value.status === "failed")
        throw new VoiceError("服务未能处理这段录音，请重录后再提交。", 422);
      await delay(1_500, signal);
    } while (performance.now() < until);
    throw new VoiceError("录音仍在处理，可继续查询这次提交。");
  }

  async discard(workspace: Workspace, signal: AbortSignal): Promise<void> {
    if (this.reserved && !this.completing)
      await exchange(`${uploads}/${this.reserved.uploadId}`, 204, signal, {
        method: "DELETE",
        workspace,
      });
  }
}
