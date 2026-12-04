import { AudioCapture, type CaptureFrame } from "../audio/capture.ts";
import { WorkspaceError } from "../child-workspace/session.ts";
import { sameId } from "../grants/api/primitives.ts";
import {
  cancelUpload,
  completeUpload,
  fitsUploadLimits,
  prepareUpload,
  putUpload,
  readProcessingJob,
  recordingScope,
  reserveUpload,
  uploadDurationLimit,
} from "./client.ts";
import type { UploadPayload } from "./client.ts";
import { RecordingError } from "./contracts.ts";
import type {
  PracticeRecordingRef,
  RecordingJob,
  RecordingPhase,
  RecordingPurpose,
  RecordingScope,
  Reservation,
} from "./contracts.ts";

interface RecordingAuthorization {
  readonly purpose: RecordingPurpose;
  readonly sessionId?: string;
  readonly consentId?: string;
  readonly localMaximumMs?: number;
  readonly practice?: PracticeRecordingRef;
}

type RecordingCapture = Pick<AudioCapture, "prepare" | "start" | "finish" | "cancel">;

interface Submission {
  readonly reserveKey: string;
  readonly completeKey: string;
  payload: UploadPayload | null;
  reservation: Reservation | null;
  uploaded: boolean;
  completing: boolean;
  jobId: string | null;
}

function detail(error: unknown): string {
  return error instanceof RecordingError || error instanceof WorkspaceError
    ? error.message
    : "连接中断或响应未能核实，请检查网络后重试。";
}

export class RecordingFlow {
  phase: RecordingPhase = "closed";
  message = "";
  durationMs = 0;
  readonly levels: number[] = [];
  job: RecordingJob | null = null;
  private child = "";
  private scope: RecordingScope | null = null;
  private wav: Blob | null = null;
  private submission: Submission | null = null;
  private request: AbortController | null = null;
  private expiry?: ReturnType<typeof setTimeout>;
  private poll?: ReturnType<typeof setTimeout>;
  private readonly selected: () => string | null;
  private readonly changed: () => void;
  private readonly capture: RecordingCapture;
  private readonly authorization: RecordingAuthorization;

  constructor(
    selected: () => string | null,
    changed: () => void,
    capture: RecordingCapture = new AudioCapture(),
    authorization: RecordingAuthorization = { purpose: "service" },
  ) {
    this.selected = selected;
    this.changed = changed;
    this.capture = capture;
    const { practice } = authorization;
    this.authorization = {
      ...authorization,
      practice: practice && {
        trainingSessionId: practice.trainingSessionId,
        itemId: practice.itemId,
        attemptId: practice.attemptId,
      },
    };
  }

  get active(): boolean {
    return this.phase !== "closed";
  }
  get needsConfirmation(): boolean {
    return [
      "starting",
      "recording",
      "encoding",
      "review",
      "reserving",
      "uploading",
      "completing",
      "processing",
      "upload-error",
      "job-error",
      "cancelling",
      "cancel-error",
    ].includes(this.phase);
  }
  get hasReservation(): boolean {
    return Boolean(this.submission?.reservation);
  }

  get reviewAudio(): Blob | null {
    return this.phase === "review" ? this.wav : null;
  }

  get fitsUpload(): boolean {
    const limits = this.scope?.context;
    return !!this.wav && !!limits && fitsUploadLimits(this.wav, limits);
  }

  private show(phase: RecordingPhase, message = ""): void {
    this.phase = phase;
    this.message = message;
    this.changed();
  }

  private begin(): AbortController {
    this.request?.abort();
    clearTimeout(this.poll);
    this.request = new AbortController();
    return this.request;
  }

  private current(request: AbortController): boolean {
    if (request !== this.request || request.signal.aborted) return false;
    if (this.selected() === this.child) return true;
    this.suspend();
    return false;
  }

  private clean(): void {
    this.request?.abort();
    this.request = null;
    clearTimeout(this.poll);
    clearTimeout(this.expiry);
    this.capture.cancel();
    this.levels.length = 0;
    this.durationMs = 0;
    this.wav = null;
    this.scope = null;
    this.submission = null;
    this.job = null;
  }

  suspend(): void {
    const transfer = this.submission;
    if (
      transfer?.reservation &&
      !transfer.completing &&
      !transfer.jobId &&
      this.scope &&
      this.selected() === this.child
    )
      void cancelUpload(this.scope, transfer.reservation.uploadId, AbortSignal.timeout(3000)).catch(
        () => {},
      );
    this.clean();
    this.child = "";
    this.show("closed");
  }

  unavailable(message: string): void {
    this.clean();
    this.show("unavailable", message);
  }

  private async authorize(request: AbortController): Promise<RecordingScope | null> {
    try {
      const next = await recordingScope(
        this.child,
        AbortSignal.any([request.signal, AbortSignal.timeout(15000)]),
        this.authorization.purpose,
      );
      if (!this.current(request)) return null;
      const old = this.scope;
      const { sessionId, consentId } = this.authorization;
      if (
        (sessionId && !sameId(sessionId, next.sessionId)) ||
        (consentId && !sameId(consentId, next.context.consentId)) ||
        (old &&
          (!sameId(old.sessionId, next.sessionId) ||
            !sameId(old.context.consentId, next.context.consentId) ||
            old.origin !== next.origin))
      )
        throw new RecordingError("儿童会话或录音用途同意已变化，请重新打开录音。", 403);
      clearTimeout(this.expiry);
      this.scope = next;
      this.expiry = setTimeout(
        () => this.unavailable("儿童会话已到期，请重新进入。"),
        Math.min(Math.max(0, next.expires - performance.now()), 2147483647),
      );
      return next;
    } catch (error: unknown) {
      if (this.current(request)) this.unavailable(detail(error));
      return null;
    }
  }

  async open(): Promise<void> {
    this.clean();
    this.child = this.selected() ?? "";
    if (!this.child) {
      this.show("unavailable", "请先由监护人进入儿童工作区。");
      return;
    }
    const request = this.begin();
    this.show("checking", "正在核对儿童工作区和录音用途…");
    if ((await this.authorize(request)) && this.current(request)) this.show("ready");
  }

  prepare(): void {
    if (!["checking", "ready", "interrupted", "cancelled", "failed"].includes(this.phase)) return;
    try {
      this.capture.prepare();
    } catch {
      this.capture.cancel();
    }
  }

  async start(): Promise<void> {
    if (!["ready", "interrupted", "cancelled", "failed"].includes(this.phase)) return;
    this.prepare();
    const request = this.begin();
    this.submission = null;
    this.job = null;
    this.levels.length = 0;
    this.durationMs = 0;
    this.show("starting", "正在核对录音许可并打开麦克风…");
    const scope = await this.authorize(request);
    if (!scope || !this.current(request)) return;
    try {
      const uploadMaximumMs = uploadDurationLimit(scope.context);
      const localMaximumMs = this.authorization.localMaximumMs ?? uploadMaximumMs;
      const expression = scope.context.purpose === "service";
      const started = await this.capture.start({
        maximumMs: expression ? Math.min(localMaximumMs, uploadMaximumMs) : localMaximumMs,
        preserveLevels: !expression,
        frame: (frame: CaptureFrame) => {
          if (!this.current(request)) return;
          this.durationMs = frame.durationMs;
          if (this.levels.length >= 31) this.levels.shift();
          this.levels.push(frame.amplitude);
          this.show("recording");
        },
        interrupted: (message) => {
          if (this.current(request)) this.interrupt(message);
        },
        limit: () => {
          if (this.current(request)) void this.finish();
        },
      });
      if (started && this.current(request)) this.show("recording");
    } catch (error: unknown) {
      if (this.current(request))
        this.interrupt(error instanceof Error ? error.message : "麦克风没有开始采样。");
    }
  }

  interrupt(
    message = "本段录音已丢弃。",
    state: "interrupted" | "cancelled" = "interrupted",
  ): void {
    if (this.phase === "checking") {
      this.capture.cancel();
      return;
    }
    if (
      !["ready", "starting", "recording", "encoding", "review", "interrupted"].includes(this.phase)
    )
      return;
    this.begin();
    this.capture.cancel();
    this.wav = null;
    this.submission = null;
    this.durationMs = 0;
    this.levels.length = 0;
    this.show(state, message);
  }

  async finish(): Promise<void> {
    if (this.phase === "checking" || this.phase === "ready") {
      this.capture.cancel();
      return;
    }
    if (this.phase === "starting") {
      this.interrupt("麦克风尚未开始采样，可以重新录音。");
      return;
    }
    if (this.phase !== "recording" || !this.scope) return;
    const request = this.begin();
    this.show("encoding", "正在整理录音…");
    try {
      const wav = await this.capture.finish();
      if (!this.current(request)) return;
      const frames = (wav.size - 44) / 2;
      if (
        wav.type !== "audio/wav" ||
        !Number.isInteger(frames) ||
        frames < this.scope.context.minDurationMs * 16
      )
        throw new Error("没有录到足够的声音，请重新录音。");
      this.wav = wav;
      this.durationMs = Math.round(frames / 16);
      const limitSeconds = Math.floor(uploadDurationLimit(this.scope.context)) / 1000;
      this.show(
        "review",
        this.fitsUpload
          ? "录音仅在本页。确认提交后才会上传。"
          : `录音仅在本页，可试听。当前服务最多接收 ${limitSeconds} 秒，请缩短后重录。`,
      );
    } catch (error: unknown) {
      if (this.current(request))
        this.interrupt(error instanceof Error ? error.message : "录音整理失败。");
    }
  }

  async submit(): Promise<void> {
    if ((this.phase !== "review" && this.phase !== "upload-error") || !this.wav || !this.fitsUpload)
      return;
    const request = this.begin();
    const wav = this.wav;
    this.show("reserving", "正在核对用途和本段录音…");
    const scope = await this.authorize(request);
    if (!scope || !this.current(request)) return;
    this.submission ??= {
      reserveKey: crypto.randomUUID(),
      completeKey: crypto.randomUUID(),
      payload: null,
      reservation: null,
      uploaded: false,
      completing: false,
      jobId: null,
    };
    const item = this.submission;
    try {
      if (item.payload && !item.completing && !this.fitsUpload)
        throw new RecordingError("这段录音已不符合当前服务的时长或大小要求。", 422);
      item.payload ??= await prepareUpload(wav, scope, request.signal);
      if (!this.current(request)) return;
      item.reservation ??= await reserveUpload(
        scope,
        item.payload,
        item.reserveKey,
        request.signal,
        this.authorization.practice,
      );
      if (!this.current(request)) {
        if (
          this.scope?.sessionId === scope.sessionId &&
          this.selected() === scope.childId &&
          this.submission !== item
        )
          void cancelUpload(scope, item.reservation.uploadId, AbortSignal.timeout(3000)).catch(
            () => {},
          );
        return;
      }
      if (!item.uploaded) {
        this.show("uploading", "正在上传已确认的录音…");
        await putUpload(scope, item.reservation, wav, request.signal);
        if (!this.current(request)) return;
        item.uploaded = true;
      }
      this.show("completing", "录音已上传，正在请求处理…");
      item.completing = true;
      item.jobId = await completeUpload(
        scope,
        item.reservation.uploadId,
        item.payload.sha256,
        item.completeKey,
        request.signal,
      );
      if (!this.current(request)) return;
      this.wav = null;
      item.payload = null;
      this.show("processing", "服务端已受理，正在查询任务…");
      await this.queryJob();
    } catch (error: unknown) {
      if (!this.current(request)) return;
      if (error instanceof RecordingError && [401, 403].includes(error.status)) {
        this.unavailable(error.message);
        return;
      }
      if (!item.payload && error instanceof RecordingError) {
        this.submission = null;
        this.wav = null;
        this.show("interrupted", error.message);
        return;
      }
      if (error instanceof RecordingError && [410, 413, 415, 422].includes(error.status)) {
        if (item.reservation && !item.completing)
          void cancelUpload(scope, item.reservation.uploadId, AbortSignal.timeout(3000)).catch(
            () => {},
          );
        this.wav = null;
        this.submission = null;
        this.show("failed", error.message + " 请重新录音。");
        return;
      }
      this.show("upload-error", detail(error) + " 本次尚未核实处理结果，可用原提交标识重试。");
    }
  }

  async queryJob(): Promise<void> {
    const item = this.submission;
    if (!this.scope || !item?.reservation || !item.jobId) return;
    const request = this.begin();
    try {
      const job = await readProcessingJob(
        this.scope,
        item.reservation.uploadId,
        item.jobId,
        request.signal,
      );
      if (!this.current(request)) return;
      if (
        this.job &&
        (job.revision < this.job.revision ||
          (job.revision === this.job.revision && job.status !== this.job.status))
      )
        throw new RecordingError("任务版本不一致，请重新查询。");
      this.job = job;
      if (job.status === "queued" || job.status === "running") {
        this.show(
          "processing",
          job.status === "queued" ? "录音已排队，等待处理。" : "服务端正在校验和处理录音。",
        );
        this.poll = setTimeout(() => {
          if (this.current(request)) void this.queryJob();
        }, 1000);
      } else if (job.status === "succeeded") this.show("succeeded", "录音处理完成。");
      else if (job.status === "cancelled") this.show("cancelled", "服务端已取消这次录音任务。");
      else
        this.show(
          "failed",
          job.errorCode === "NO_AUDIO" ? "录音中没有可处理的声音。" : "服务端未能处理本段录音。",
        );
    } catch (error: unknown) {
      if (!this.current(request)) return;
      if (error instanceof RecordingError && [401, 403].includes(error.status))
        this.unavailable(error.message);
      else this.show("job-error", detail(error) + " 处理结果尚未核实，可再次查询原任务。");
    }
  }

  async cancel(): Promise<void> {
    if (this.phase === "cancelling") return;
    const item = this.submission;
    const scope = this.scope;
    if (!item?.reservation || !scope) {
      if (["reserving", "upload-error"].includes(this.phase)) {
        this.begin();
        this.submission = null;
        this.wav = null;
        this.show("cancelled", "已停止本页上传。未取得标识的在途预留由服务端到期回收。");
      } else this.interrupt("本段录音已丢弃。", "cancelled");
      return;
    }
    const request = this.begin();
    this.wav = null;
    item.payload = null;
    this.show("cancelling", "正在请求服务端停止本次上传…");
    try {
      await cancelUpload(scope, item.reservation.uploadId, request.signal);
      if (!this.current(request)) return;
      if (item.jobId) {
        await this.queryJob();
        return;
      }
      this.submission = null;
      this.show("cancelled", "服务端已处理本次上传的取消请求。");
    } catch (error: unknown) {
      if (!this.current(request)) return;
      if (error instanceof RecordingError && error.status === 409 && item.jobId) {
        await this.queryJob();
        return;
      }
      if (error instanceof RecordingError && [401, 403].includes(error.status))
        this.unavailable(error.message);
      else this.show("cancel-error", detail(error) + " 服务端的取消结果尚未确认。");
    }
  }
}
