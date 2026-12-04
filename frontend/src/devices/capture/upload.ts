import { sameId } from "../../grants/api/primitives.ts";
import {
  completeUpload,
  prepareUpload,
  putUpload,
  readProcessingJob,
  recordingScope,
  reserveUpload,
  type UploadPayload,
} from "../../recording-upload/client.ts";
import type { RecordingJob, Reservation } from "../../recording-upload/contracts.ts";
import { DeviceError } from "../api.ts";
import type { Capture, CaptureApi } from "./api.ts";

export class CapturedUpload {
  private consentId: string | null = null;
  private clip: UploadPayload | null = null;
  private reservation: Reservation | null = null;
  private transferred = false;
  private jobId: string | null = null;

  constructor(
    private readonly api: CaptureApi,
    private readonly capture: Capture,
  ) {}

  async read(signal: AbortSignal): Promise<RecordingJob> {
    const scope = await recordingScope(this.capture.childId, signal, "service");
    if (
      !sameId(scope.sessionId, this.api.scope.sessionId) ||
      (this.consentId !== null && !sameId(this.consentId, scope.context.consentId))
    )
      throw new DeviceError("儿童会话或原录音授权已经变化，请重新进入录音。", 403);
    this.consentId ??= scope.context.consentId;
    if (!this.jobId) {
      const manifest = this.capture.audio;
      if (!manifest) throw new DeviceError("当前没有通过停录确认的外设录音。", 409);
      if (!this.clip) {
        const wav = await this.api.audio(this.capture, signal);
        const clip = await prepareUpload(wav, scope, signal);
        if (clip.sha256 !== manifest.sha256 || clip.durationMs !== manifest.durationMs)
          throw new DeviceError("外设音频与签名清单不符。", 422);
        this.clip = clip;
      }
      const { clip } = this;
      if (!this.reservation) {
        this.reservation = await reserveUpload(scope, clip, this.capture.captureId, signal);
      }
      if (!this.transferred) {
        await putUpload(scope, this.reservation, clip.wav, signal);
        this.transferred = true;
      }
      this.jobId = await completeUpload(
        scope,
        this.reservation.uploadId,
        clip.sha256,
        this.capture.captureId,
        signal,
      );
      this.clip = null;
    }
    if (!this.reservation) throw new DeviceError("当前录音上传回执无法核对。");
    return readProcessingJob(scope, this.reservation.uploadId, this.jobId, signal);
  }
}
