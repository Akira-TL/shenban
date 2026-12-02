import { WorkspaceError } from "../../child-workspace/session.ts";
import { sameId } from "../../grants/api/primitives.ts";
import { RecordingFlow } from "../../recording-upload/flow.ts";
import { checkSession, CollectionError } from "../api.ts";
import type { CollectionItem } from "../contracts.ts";
import { confirmSample, matchesInput, readCapture, readQualityJob, submitSample } from "./api.ts";
import type { Confirmation, Submission } from "./api.ts";
import { purpose } from "./contracts.ts";
import type { CaptureContext, SampleReceipt, SampleView } from "./contracts.ts";

interface QualityTarget {
  readonly receipt: SampleReceipt;
  readonly input: Submission["input"];
  revision: number;
}

export type QualityState =
  | { readonly phase: "checking-upload" | "upload" | "retry-upload" | "submission-failed" }
  | { readonly phase: "submitting" | "retry-submission"; readonly request: Submission }
  | { readonly phase: "checking" | "retry-check"; readonly target: QualityTarget }
  | { readonly phase: "result"; readonly sample: SampleView }
  | { readonly phase: "confirming" | "retry-confirm"; readonly request: Confirmation };

interface Attempt {
  readonly item: CollectionItem;
  readonly controller: AbortController;
  readonly previous: SampleView | undefined;
  attemptId: string | null;
  quality: QualityState | null;
  message: string;
}

interface CaptureOptions {
  readonly selected: () => string | null;
  readonly changed: () => void;
  readonly finished: () => void;
  readonly returnAfterItem: boolean;
  readonly localMaximumMs?: number;
  readonly invalid: (error: unknown) => void;
}

export function nextItem(context: CaptureContext): CollectionItem | undefined {
  const confirmed = new Set(context.collection.confirmedItemIds.map((id) => id.toLowerCase()));
  return context.plan.items.find((item) => !confirmed.has(item.itemId.toLowerCase()));
}

function confirmedSample(context: CaptureContext, item: CollectionItem): SampleView | undefined {
  if (!context.collection.confirmedItemIds.some((id) => sameId(id, item.itemId))) return undefined;
  return context.samples.find((sample) => sample.confirmed && sameId(sample.itemId, item.itemId));
}

function denied(error: unknown): boolean {
  return (
    (error instanceof CollectionError || error instanceof WorkspaceError) &&
    [401, 403, 404, 410].includes(error.status)
  );
}

function detail(error: unknown): string {
  return error instanceof CollectionError || error instanceof WorkspaceError
    ? error.message
    : "暂时无法连接采集服务，请检查网络。";
}

function checkFailure(code: string | null): string {
  if (code === "QUALITY_TIMEOUT") return "这次质量检查超时，可以重新读取或重录。";
  if (code === "QUALITY_INPUT_UNAVAILABLE" || code === "MEDIA_UNSUPPORTED")
    return "这段录音无法检查，可以重新读取或重录。";
  return "";
}

export class CaptureFlow {
  readonly recording: RecordingFlow;
  private attempt: Attempt | null = null;
  private timer: ReturnType<typeof setTimeout> | undefined;

  constructor(
    private data: CaptureContext,
    private readonly sessionId: string,
    private readonly options: CaptureOptions,
  ) {
    this.recording = new RecordingFlow(options.selected, () => this.recordingChanged(), undefined, {
      purpose,
      sessionId,
      consentId: data.collection.consentId,
      localMaximumMs: options.localMaximumMs,
    });
  }

  get context(): CaptureContext {
    return this.data;
  }

  get item(): CollectionItem | undefined {
    return this.attempt?.item;
  }

  get previous(): SampleView | undefined {
    const attempt = this.attempt;
    if (!attempt?.previous) return undefined;
    const current = confirmedSample(this.data, attempt.item);
    return current && sameId(current.sampleId, attempt.previous.sampleId) ? current : undefined;
  }

  get quality(): QualityState | null {
    return this.attempt?.quality ?? null;
  }

  get message(): string {
    return this.attempt?.message ?? "";
  }

  get goesToSamples(): boolean {
    const confirmed = new Set(this.data.collection.confirmedItemIds.map((id) => id.toLowerCase()));
    if (this.item) confirmed.add(this.item.itemId.toLowerCase());
    return this.options.returnAfterItem || confirmed.size === this.data.plan.items.length;
  }

  private current(attempt: Attempt): boolean {
    return (
      this.attempt === attempt &&
      !attempt.controller.signal.aborted &&
      !document.hidden &&
      this.options.selected() === this.data.collection.childId
    );
  }

  private stop(): void {
    this.attempt?.controller.abort();
    this.attempt = null;
    clearTimeout(this.timer);
    this.recording.suspend();
  }

  dispose(): void {
    this.stop();
  }

  open(item: CollectionItem, retake = false, message = ""): void {
    this.stop();
    const previous = confirmedSample(this.data, item);
    const attempt: Attempt = {
      item,
      controller: new AbortController(),
      previous,
      attemptId: null,
      quality: null,
      message,
    };
    this.attempt = attempt;
    const latest = retake
      ? undefined
      : this.data.samples.find((sample) => sameId(sample.itemId, item.itemId));
    if (!latest) {
      void this.recording.open();
      return;
    }
    if (latest.status === "quality_pending" || latest.status === "quality_failed") {
      this.startCheck(attempt, { receipt: latest, input: latest, revision: latest.revision });
      return;
    }
    this.show(attempt, { phase: "result", sample: latest }, message);
  }

  async verifyAccess(): Promise<void> {
    const attempt = this.attempt;
    if (!attempt || !this.current(attempt)) return;
    try {
      await this.readCurrent(attempt);
    } catch (error) {
      if (this.current(attempt) && denied(error)) this.options.invalid(error);
    }
  }

  private show(attempt: Attempt, quality: QualityState | null, message = ""): void {
    if (!this.current(attempt)) return;
    attempt.quality = quality;
    attempt.message = message;
    this.options.changed();
  }

  private session(attempt: Attempt) {
    return checkSession(this.data.collection.childId, attempt.controller.signal, this.sessionId);
  }

  private async readCurrent(attempt: Attempt) {
    const data = await readCapture(this.data.collection, attempt.controller.signal);
    const session = await this.session(attempt);
    if (!data.recordingAvailable)
      throw new CollectionError(data.unavailableReason ?? "当前录音条件不可用，请稍后再试。", 410);
    return { data, session };
  }

  start(): void {
    const attempt = this.attempt;
    if (!attempt || !this.current(attempt) || attempt.quality) return;
    if (!["ready", "cancelled", "failed", "interrupted"].includes(this.recording.phase)) return;
    attempt.attemptId = crypto.randomUUID();
    void this.recording.start();
  }

  submit(): void {
    const attempt = this.attempt;
    if (!attempt || !this.current(attempt) || !attempt.attemptId || attempt.quality) return;
    if (this.recording.phase !== "review" || !this.recording.fitsUpload) return;
    void this.upload(attempt);
  }

  private async upload(attempt: Attempt): Promise<void> {
    this.show(attempt, { phase: "checking-upload" }, "正在核对采集计划与录音用途…");
    try {
      const { data } = await this.readCurrent(attempt);
      if (!this.current(attempt)) return;
      this.data = data;
      this.show(attempt, { phase: "upload" });
      await this.recording.submit();
    } catch (error) {
      if (this.handleAccessError(attempt, error)) return;
      this.show(attempt, { phase: "retry-upload" }, detail(error));
    }
  }

  private recordingChanged(): void {
    const attempt = this.attempt;
    if (!attempt || !this.current(attempt)) return;
    if (this.recording.phase === "unavailable") void this.verifyAccess();
    const job = this.recording.job;
    if (
      attempt.quality?.phase === "upload" &&
      this.recording.phase === "succeeded" &&
      job?.resultRef &&
      attempt.attemptId
    ) {
      void this.writeSample(attempt, {
        key: crypto.randomUUID(),
        input: {
          itemId: attempt.item.itemId,
          attemptId: attempt.attemptId,
          recordingId: job.resultRef,
        },
      });
    } else {
      this.options.changed();
    }
  }

  private async writeSample(attempt: Attempt, request: Submission): Promise<void> {
    this.show(attempt, { phase: "submitting", request }, "正在提交这段录音进行质量检查…");
    const signal = attempt.controller.signal;
    try {
      const { data: fresh, session } = await this.readCurrent(attempt);
      if (!this.current(attempt)) return;
      this.data = fresh;
      const matching = fresh.samples.find((sample) => matchesInput(sample, request.input));
      const receipt =
        matching ??
        (await submitSample(fresh.collection.collectionId, request, session.csrfToken, signal));
      if (!this.current(attempt)) return;
      this.startCheck(attempt, {
        receipt,
        input: request.input,
        revision: matching?.revision ?? 0,
      });
    } catch (error) {
      if (this.handleAccessError(attempt, error)) return;
      if (error instanceof CollectionError && [409, 422].includes(error.status)) {
        this.show(attempt, { phase: "submission-failed" }, detail(error));
        return;
      }
      this.show(
        attempt,
        { phase: "retry-submission", request },
        `${detail(error)} 可以核对并重试本次提交。`,
      );
    }
  }

  private startCheck(attempt: Attempt, target: QualityTarget): void {
    this.show(attempt, { phase: "checking", target }, "正在读取录音质量检查结果…");
    void this.poll(attempt, target, performance.now() + 30_000);
  }

  private async poll(attempt: Attempt, target: QualityTarget, until: number): Promise<void> {
    if (!this.current(attempt)) return;
    try {
      const job = await readQualityJob(
        this.data.collection,
        target.receipt,
        target.input,
        attempt.controller.signal,
      );
      if (!this.current(attempt)) return;
      if (job.sample.revision < target.revision)
        throw new CollectionError("检查结果版本有变化，请重新读取。");
      target.revision = job.sample.revision;
      if (job.status === "queued" || job.status === "running") {
        if (performance.now() >= until) {
          this.show(attempt, { phase: "retry-check", target }, "检查尚未返回结果，可以继续查询。");
          return;
        }
        this.show(
          attempt,
          { phase: "checking", target },
          job.status === "queued" ? "录音已排队，等待质量检查…" : "正在检查录音…",
        );
        this.timer = setTimeout(() => void this.poll(attempt, target, until), 1_000);
      } else {
        const { data } = await this.readCurrent(attempt);
        if (!this.current(attempt)) return;
        this.data = data;
        const refreshed = data.samples.find((sample) =>
          sameId(sample.sampleId, job.sample.sampleId),
        );
        const sample =
          refreshed && refreshed.revision >= job.sample.revision ? refreshed : job.sample;
        this.show(attempt, { phase: "result", sample }, checkFailure(job.errorCode));
      }
    } catch (error) {
      if (this.handleAccessError(attempt, error)) return;
      this.show(attempt, { phase: "retry-check", target }, detail(error));
    }
  }

  retry(): void {
    const attempt = this.attempt;
    if (!attempt || !this.current(attempt)) return;
    const { quality } = attempt;
    if (!quality || quality.phase === "upload") {
      if (this.recording.phase === "upload-error") void this.upload(attempt);
      else if (this.recording.phase === "job-error") void this.recording.queryJob();
      else if (this.recording.phase === "unavailable") void this.recording.open();
    } else if (quality.phase === "retry-upload") void this.upload(attempt);
    else if (quality.phase === "retry-submission") void this.writeSample(attempt, quality.request);
    else if (quality.phase === "retry-check") this.startCheck(attempt, quality.target);
    else if (quality.phase === "result" && quality.sample.status === "quality_failed") {
      const sample = quality.sample;
      this.startCheck(attempt, { receipt: sample, input: sample, revision: sample.revision });
    } else if (quality.phase === "retry-confirm")
      void this.writeConfirmation(attempt, quality.request);
  }

  confirm(): void {
    const attempt = this.attempt;
    if (!attempt || !this.current(attempt) || attempt.quality?.phase !== "result") return;
    const { sample } = attempt.quality;
    if (sample.status !== "accepted" || sample.confirmed) return;
    void this.writeConfirmation(attempt, {
      key: crypto.randomUUID(),
      sample,
      previous: attempt.previous,
    });
  }

  private async writeConfirmation(attempt: Attempt, request: Confirmation): Promise<void> {
    this.show(attempt, { phase: "confirming", request }, "正在保存这题的确认结果…");
    const signal = attempt.controller.signal;
    try {
      const { data, session } = await this.readCurrent(attempt);
      if (!this.current(attempt)) return;
      let fresh = data;
      const confirmed = confirmedSample(fresh, attempt.item);
      if (!confirmed || !sameId(confirmed.sampleId, request.sample.sampleId)) {
        const latest = fresh.samples.find((sample) => sameId(sample.itemId, attempt.item.itemId));
        if (
          request.previous?.sampleId.toLowerCase() !== confirmed?.sampleId.toLowerCase() ||
          !latest ||
          !sameId(latest.sampleId, request.sample.sampleId) ||
          latest.revision !== request.sample.revision
        ) {
          this.data = fresh;
          this.open(attempt.item, false, "本题的录音已变化，请重新核对。");
          return;
        }
        const receipt = await confirmSample(request, session.csrfToken, signal);
        if (!this.current(attempt)) return;
        ({ data: fresh } = await this.readCurrent(attempt));
        if (
          fresh.collection.revision < receipt.collectionRevision ||
          (fresh.collection.revision === receipt.collectionRevision &&
            (fresh.collection.confirmedItemIds.length !== receipt.confirmedCount ||
              !fresh.samples.some(
                (sample) => sample.confirmed && sameId(sample.sampleId, receipt.sample.sampleId),
              )))
        )
          throw new CollectionError("确认进度暂未核对，请重新读取。", 0, true);
      }
      if (!this.current(attempt)) return;
      this.data = fresh;
      this.advance();
    } catch (error) {
      if (this.handleAccessError(attempt, error)) return;
      this.show(
        attempt,
        { phase: "retry-confirm", request },
        `${detail(error)} 可以重新核对本次确认。`,
      );
    }
  }

  private handleAccessError(attempt: Attempt, error: unknown): boolean {
    if (!this.current(attempt)) return true;
    if (!denied(error)) {
      if (error instanceof CollectionError && error.status === 503) void this.verifyAccess();
      return false;
    }
    this.options.invalid(error);
    return true;
  }

  advance(): void {
    const next = nextItem(this.data);
    if (next && !this.options.returnAfterItem) this.open(next);
    else this.options.finished();
  }
}
