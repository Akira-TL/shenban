import {
  cancelUpload,
  completeUpload,
  prepareUpload,
  putUpload,
  readProcessingJob,
  reserveUpload,
} from "../../recording-upload/client.ts";
import type { UploadPayload } from "../../recording-upload/client.ts";
import { RecordingError } from "../../recording-upload/contracts.ts";
import type {
  AssessmentRecordingScope,
  RecordingJob,
  Reservation,
} from "../../recording-upload/contracts.ts";
import { waitForAudio } from "./access.ts";

export class AssessmentUpload {
  private readonly reserveKey = crypto.randomUUID();
  private readonly completeKey = crypto.randomUUID();
  private payload: UploadPayload | null = null;
  private reservation: Reservation | null = null;
  private uploaded = false;
  private completing = false;
  private jobId: string | null = null;
  private lastJob: RecordingJob | null = null;

  constructor(private scope: AssessmentRecordingScope) {}

  get completionRequested(): boolean {
    return this.completing;
  }

  async send(
    scope: AssessmentRecordingScope,
    wav: Blob,
    signal: AbortSignal,
    status: (message: string) => void,
  ): Promise<void> {
    this.scope = scope;
    try {
      signal.throwIfAborted();
      if (!this.payload) {
        try {
          this.payload = await prepareUpload(wav, scope);
        } catch (error) {
          if (error instanceof RecordingError) throw new RecordingError(error.message, 422);
          throw error;
        }
      }
      signal.throwIfAborted();
      this.reservation ??= await reserveUpload(scope, this.payload, this.reserveKey, signal);
      signal.throwIfAborted();
      if (!this.uploaded) {
        status("正在上传已确认的录音…");
        await putUpload(scope, this.reservation, wav, signal);
        signal.throwIfAborted();
        this.uploaded = true;
      }
      status("正在请求服务端处理录音…");
      this.completing = true;
      this.jobId = await completeUpload(
        scope,
        this.reservation.uploadId,
        this.payload.sha256,
        this.completeKey,
        signal,
      );
      this.payload = null;
      signal.throwIfAborted();
    } finally {
      if (signal.aborted) this.discard();
    }
  }

  async result(signal: AbortSignal, status: (message: string) => void): Promise<string | null> {
    const uploadId = this.reservation?.uploadId;
    if (!uploadId || !this.jobId) throw new RecordingError("录音处理任务尚未取得回执。");
    const deadline = performance.now() + 30_000;
    signal.throwIfAborted();
    while (performance.now() < deadline) {
      const job = await readProcessingJob(this.scope, uploadId, this.jobId, signal);
      signal.throwIfAborted();
      const previous = this.lastJob;
      if (
        previous &&
        (job.revision < previous.revision ||
          (job.revision === previous.revision && job.status !== previous.status))
      ) {
        throw new RecordingError("录音处理任务回执的版本不一致。");
      }
      this.lastJob = job;
      if (job.status === "succeeded" && job.resultRef) return job.resultRef;
      if (job.status === "failed" || job.status === "cancelled") {
        const message =
          job.status === "cancelled"
            ? "本次录音处理已取消。"
            : job.errorCode === "NO_AUDIO"
              ? "录音中没有可处理的声音。"
              : "服务端未能处理本段录音。";
        throw new RecordingError(message, 422);
      }
      status(job.status === "queued" ? "录音已排队，等待处理。" : "服务端正在处理录音…");
      await waitForAudio(1000, signal);
    }
    return null;
  }

  discard(): void {
    this.payload = null;
    const reservation = this.reservation;
    this.reservation = null;
    if (reservation && !this.completing) {
      void cancelUpload(this.scope, reservation.uploadId, AbortSignal.timeout(3000)).catch(
        () => {},
      );
    }
  }
}
