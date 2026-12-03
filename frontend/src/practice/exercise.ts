import { isUuid, sameId } from "../grants/api/primitives.ts";
import { RecordingFlow } from "../recording-upload/flow.ts";
import type { PracticeContent, PracticeItem } from "./api/catalog.ts";
import { matchesAttempt, readAttempts, writeAttempt } from "./api/sessions.ts";
import type {
  ActiveInterval,
  AttemptBinding,
  AttemptInput,
  TrainingAttempt,
  TrainingSession,
} from "./api/sessions.ts";
import { accessDenied, boundChild, PracticeError, practiceError } from "./api/transport.ts";
import type { ChildBinding } from "./api/transport.ts";
import type { PracticeClock } from "./clock.ts";
import { completionHref, practiceHref } from "./routes.ts";
import { ScenarioEditor, type ScenarioRecording } from "./scenario-editor.ts";
import { SentenceEditor } from "./sentence-editor.ts";
import { showAttempt, showQuestion, ui } from "./view.ts";

interface ExerciseContext {
  readonly child: ChildBinding;
  readonly content: PracticeContent;
  readonly session: TrainingSession;
  readonly attempts: readonly TrainingAttempt[];
  readonly signal: AbortSignal;
  readonly clock: PracticeClock;
  readonly paused: boolean;
  readonly failAccess: (error: unknown) => void;
}

interface CaptureAttempt {
  readonly binding: AttemptBinding;
  readonly flow: RecordingFlow;
  finished: boolean;
  intervals: readonly ActiveInterval[] | null;
}

interface Demonstration {
  readonly audio: HTMLAudioElement;
  readonly rate: number;
  playing: boolean;
}

export class Exercise {
  private readonly receipts: Map<string, TrainingAttempt>;
  private readonly sentence: SentenceEditor;
  private readonly scenario: ScenarioEditor;
  private item: PracticeItem;
  private clip: CaptureAttempt | null = null;
  private demo: Demonstration | null = null;
  private pending: AttemptInput | null = null;
  private saving = false;
  private heldPointer: number | null = null;
  private paused: boolean;
  private disposed = false;
  private message = "";
  private unavailableDemo = false;

  constructor(
    private readonly context: ExerciseContext,
    item: PracticeItem,
  ) {
    this.item = item;
    this.paused = context.paused;
    this.receipts = new Map(context.attempts.map((entry) => [entry.itemId.toLowerCase(), entry]));
    this.sentence = new SentenceEditor(
      context.signal,
      () => this.stopDemo(),
      () => this.render(),
      (answer) => this.submitAnswer(answer),
    );
    this.scenario = new ScenarioEditor(
      context.child,
      context.content.category,
      context.signal,
      () => this.stopDemo(),
      () => this.render(),
      (answer, capture) => this.submitAnswer(answer, capture),
    );
    const events = { signal: context.signal };
    const listen = (button: HTMLButtonElement, action: () => void) => {
      button.addEventListener("click", action, events);
    };
    listen(ui.demo, () => this.playDemo(1));
    listen(ui.slow, () => this.playDemo(0.75));
    listen(ui.mic, () => void this.record());
    ui.hold.addEventListener("pointerdown", (event) => this.beginHold(event), events);
    ui.hold.addEventListener("pointerup", (event) => this.releaseHold(event), events);
    ui.hold.addEventListener("pointercancel", (event) => this.releaseHold(event, true), events);
    ui.hold.addEventListener(
      "lostpointercapture",
      (event) => this.releaseHold(event, true),
      events,
    );
    ui.hold.addEventListener(
      "click",
      (event) => {
        if (event.detail === 0) void this.record();
      },
      events,
    );
    listen(ui.submit, () => this.submitRecording());
    listen(ui.empty, () => this.submitEmpty());
    listen(ui.cancel, () => this.cancelRecording());
    listen(ui.retry, () => this.retry());
    listen(ui.previous, () => this.move(-1));
    listen(ui.next, () => this.move(1));
    listen(ui.skip, () => this.skip());
    listen(ui.finish, () => this.finish());
    listen(ui.rest, () => this.rest());
    listen(ui.resume, () => this.resume());
    context.signal.addEventListener("abort", () => this.dispose(), { once: true });
    this.showItem();
  }

  get restingSessionId(): string | null {
    return this.paused ? this.context.session.trainingSessionId : null;
  }

  private get usable(): boolean {
    return !this.disposed && !this.context.signal.aborted && !this.paused && !document.hidden;
  }

  private get clipBusy(): boolean {
    return this.clip?.flow.phase === "checking" || this.clip?.flow.needsConfirmation === true;
  }

  private get canChangeItem(): boolean {
    return this.usable && this.clip?.flow.phase !== "recording" && !this.clipBusy && !this.pending;
  }

  private get canRecord(): boolean {
    return (
      this.usable &&
      !this.pending &&
      !this.demo &&
      !this.sentence.playing &&
      !this.scenario.playing &&
      (!this.clipBusy || this.clip?.flow.phase === "review") &&
      !!navigator.mediaDevices?.getUserMedia &&
      typeof AudioContext !== "undefined" &&
      typeof crypto.randomUUID === "function"
    );
  }

  private get canSubmitEmpty(): boolean {
    const clip = this.clip;
    return !!clip?.finished && clip.flow.phase === "interrupted" && !this.pending;
  }

  private showItem(): void {
    const { content, session } = this.context;
    const index = content.items.indexOf(this.item);
    history.replaceState(
      history.state,
      "",
      practiceHref(content.kind, { ...session, itemId: this.item.itemId }),
    );
    showQuestion(content, this.item, index, session.taskInstanceId !== null, (item) =>
      this.select(item),
    );
    this.sentence.show(this.item);
    this.scenario.show(this.item);
    showAttempt(this.receipts.get(this.item.itemId.toLowerCase()));
    this.render();
  }

  private render(): void {
    if (this.disposed || this.context.signal.aborted) return;
    const flow = this.clip?.flow;
    const recording = flow?.phase === "recording";
    const reviewing = flow?.phase === "review";
    const microphone =
      !!navigator.mediaDevices?.getUserMedia && typeof AudioContext !== "undefined";
    const last = this.receipts.get(this.item.itemId.toLowerCase());
    const canNavigate = this.canChangeItem;
    const position = this.context.content.items.indexOf(this.item);
    this.context.clock.setActive(
      this.usable &&
        !this.pending &&
        this.clip?.intervals == null &&
        (canNavigate || reviewing || recording),
    );

    ui.exercise.hidden = this.paused;
    ui.paused.hidden = !this.paused;
    ui.rest.hidden = this.paused;
    ui.demo.disabled = !canNavigate || !this.item.audioUrl;
    ui.slow.disabled = ui.demo.disabled;
    ui.slow.hidden = this.context.content.kind !== "words";
    const scenario = this.item.kind === "scenario";
    ui.demoLabel.textContent =
      this.demo?.rate === 1 ? "停止试听" : scenario ? "听提问" : "听标准发音";
    ui.slow.textContent = this.demo?.rate === 0.75 ? "停止慢速试听" : "慢速试听";

    ui.mic.disabled = !this.usable || (!recording && !this.canRecord);
    ui.hold.hidden = !scenario;
    ui.hold.disabled = !this.usable || (!recording && this.heldPointer === null && !this.canRecord);
    ui.hold.textContent =
      this.heldPointer !== null ? "松开结束" : recording ? "结束录音" : "按住说话";
    ui.mic.dataset.recording = String(recording);
    ui.micIcon.className = recording ? "ph-bold ph-stop" : "ph-bold ph-microphone";
    ui.micLabel.textContent = recording
      ? "结束录音"
      : this.clip || last
        ? "重新录音"
        : scenario
          ? "录下我的回答"
          : "开始跟读";
    ui.duration.hidden = !recording && !reviewing;
    if (flow && !ui.duration.hidden)
      ui.duration.textContent = `${(flow.durationMs / 1000).toFixed(1)} 秒`;
    ui.submit.hidden = !reviewing || flow?.fitsUpload !== true;
    ui.empty.hidden = !this.canSubmitEmpty || !!this.demo;
    ui.cancel.hidden = !this.clipBusy || !!this.pending;
    ui.retry.hidden =
      this.saving ||
      (!this.pending && flow?.phase !== "upload-error" && flow?.phase !== "job-error");
    ui.retry.textContent = this.pending
      ? "查询并重试保存"
      : flow?.phase === "job-error"
        ? "查询录音处理"
        : "重试上传";

    const mediaMessage = this.statusMessage(microphone);
    if (ui.mediaStatus.textContent !== mediaMessage) ui.mediaStatus.textContent = mediaMessage;
    ui.attemptStatus.hidden = !canNavigate;
    ui.receipt.hidden = !last || !canNavigate;
    ui.previous.disabled = !canNavigate || position === 0;
    const atEnd = position + 1 >= this.context.content.items.length;
    const answered = !scenario || last?.status === "unscored" || last?.status === "skipped";
    ui.next.disabled = !canNavigate || atEnd || !answered;
    const maySkip = this.item.kind !== "scenario" || this.item.allowSkip;
    ui.skip.disabled = !canNavigate || !maySkip || typeof crypto.randomUUID !== "function";
    ui.skip.hidden = !maySkip;
    ui.finish.disabled = !canNavigate;
    ui.finish.textContent = scenario && atEnd ? "查看情景练习总结" : "结束本次练习";
    this.sentence.update(canNavigate && !recording);
    this.scenario.update(canNavigate && !recording);
    for (const button of ui.choices.querySelectorAll("button")) button.disabled = !canNavigate;
  }

  private statusMessage(microphone: boolean): string {
    if (this.demo) return this.demo.playing ? "正在播放本题示范。" : "正在打开本题示范…";
    if (this.saving) return "正在保存本次练习…";
    if (this.message) return this.message;
    if (this.clip?.flow.phase === "recording") return "正在录音，说完后点结束。";
    if (this.clip?.flow.message) return this.clip.flow.message;
    const notes = [
      !microphone ? "当前浏览器环境无法使用麦克风。" : "",
      !this.item.audioUrl || this.unavailableDemo ? "本题的示范音频暂不可用。" : "",
    ];
    return notes.filter(Boolean).join(" ");
  }

  private stopDemo(): void {
    this.sentence.stop();
    this.scenario.stopPlayback();
    const audio = this.demo?.audio;
    this.demo = null;
    if (audio) {
      audio.pause();
      audio.removeAttribute("src");
      audio.load();
    }
  }

  private playDemo(rate: number): void {
    if (!this.canChangeItem || !this.item.audioUrl) return;
    const restart = this.demo?.rate !== rate;
    this.stopDemo();
    this.message = "";
    if (restart) {
      const audio = new Audio();
      const demo: Demonstration = { audio, rate, playing: false };
      this.demo = demo;
      this.unavailableDemo = false;
      const finish = (failed = false) => {
        if (this.demo !== demo) return;
        this.unavailableDemo = failed;
        this.stopDemo();
        this.render();
      };
      audio.addEventListener("playing", () => {
        if (this.demo !== demo) return;
        demo.playing = true;
        this.render();
      });
      audio.addEventListener("ended", () => finish());
      audio.addEventListener("pause", () => finish());
      audio.addEventListener("error", () => finish(true));
      audio.src = this.item.audioUrl;
      audio.playbackRate = rate;
      void audio.play().catch(() => finish(true));
    }
    this.render();
  }

  private beginHold(event: PointerEvent): void {
    if (!event.isPrimary || event.button !== 0 || this.heldPointer !== null || !this.canRecord)
      return;
    this.heldPointer = event.pointerId;
    ui.hold.setPointerCapture(event.pointerId);
    void this.record(event.pointerId);
  }

  private releaseHold(event: PointerEvent, interrupted = false): void {
    if (event.pointerId !== this.heldPointer) return;
    this.heldPointer = null;
    const flow = this.clip?.flow;
    if (!interrupted && flow?.phase === "recording") {
      void flow.finish();
    } else {
      this.stopCapture();
      this.render();
    }
  }

  private async record(pointer: number | null = null): Promise<void> {
    if (this.usable && this.clip?.flow.phase === "recording") {
      await this.clip.flow.finish();
      return;
    }
    if (!this.canRecord) return;
    this.stopCapture();
    if (this.item.kind === "scenario") this.scenario.beginRecording();
    this.message = "";
    const { child, session } = this.context;
    const binding: AttemptBinding = {
      trainingSessionId: session.trainingSessionId,
      itemId: this.item.itemId,
      attemptId: crypto.randomUUID(),
    };
    const authorization = {
      purpose: "service" as const,
      sessionId: child.sessionId,
      practice: binding,
    };
    const flow = new RecordingFlow(
      () => child.childId,
      () => this.captureChanged(flow),
      undefined,
      authorization,
    );
    this.clip = { binding, flow, finished: false, intervals: null };
    const opening = flow.open();
    flow.prepare();
    await opening;
    if (
      this.usable &&
      this.clip?.flow === flow &&
      flow.phase === "ready" &&
      (pointer === null || pointer === this.heldPointer)
    )
      await flow.start();
  }

  private captureChanged(flow: RecordingFlow): void {
    const clip = this.clip;
    if (!this.usable || clip?.flow !== flow) return;
    if (flow.phase === "encoding") clip.finished = true;
    if (flow.phase === "unavailable") {
      void boundChild(this.context.signal, this.context.child).catch((error: unknown) => {
        if (this.usable && this.clip === clip && accessDenied(error))
          this.context.failAccess(error);
      });
    }
    if (
      clip.intervals &&
      flow.phase === "succeeded" &&
      flow.job?.status === "succeeded" &&
      isUuid(flow.job.resultRef)
    ) {
      if (this.item.kind === "scenario") {
        const recording = {
          attemptId: clip.binding.attemptId,
          recordingId: flow.job.resultRef,
          intervals: clip.intervals,
        };
        this.stopCapture();
        void this.scenario.received(recording);
        this.render();
        return;
      }
      this.queueAttempt({
        attemptId: clip.binding.attemptId,
        itemId: clip.binding.itemId,
        recordingId: flow.job.resultRef,
        action: "record",
        activeIntervals: clip.intervals,
      });
      return;
    }
    if (
      clip.intervals &&
      flow.phase === "failed" &&
      flow.job?.status === "failed" &&
      isUuid(flow.job.jobId)
    ) {
      this.queueAttempt({
        attemptId: clip.binding.attemptId,
        itemId: clip.binding.itemId,
        recordingId: null,
        failedRecordingJobId: flow.job.jobId,
        action: "record",
        activeIntervals: clip.intervals,
      });
      return;
    }
    this.render();
  }

  private stopCapture(): void {
    const flow = this.clip?.flow;
    this.clip = null;
    if (!flow) return;
    if (
      flow.hasReservation &&
      ["completing", "processing", "job-error", "cancel-error"].includes(flow.phase)
    ) {
      void flow.cancel().finally(() => flow.suspend());
    } else {
      flow.suspend();
    }
  }

  private cancelRecording(): void {
    if (!this.usable || this.pending || !this.clip) return;
    this.stopCapture();
    this.message = "已停止本次录音。";
    this.render();
    ui.mic.focus();
  }

  private submitRecording(): void {
    const clip = this.clip;
    if (!this.usable || this.pending || clip?.flow.phase !== "review" || !clip.flow.fitsUpload)
      return;
    clip.intervals = this.context.clock.take();
    void clip.flow.submit();
  }

  private submitEmpty(): void {
    const clip = this.clip;
    if (!this.usable || !clip || !this.canSubmitEmpty || this.demo) return;
    const intervals = this.context.clock.take();
    this.queueAttempt({
      attemptId: clip.binding.attemptId,
      itemId: clip.binding.itemId,
      recordingId: null,
      action: "record",
      activeIntervals: clip.intervals ?? intervals,
    });
  }

  private skip(): void {
    if (!this.canChangeItem || typeof crypto.randomUUID !== "function") return;
    if (this.item.kind === "scenario" && !this.item.allowSkip) return;
    this.scenario.stop();
    this.stopDemo();
    this.queueAttempt({
      attemptId: crypto.randomUUID(),
      itemId: this.item.itemId,
      recordingId: null,
      action: "skip",
      activeIntervals: this.context.clock.take(),
    });
  }

  private submitAnswer(answer: string, capture: ScenarioRecording | null = null): void {
    if (!this.canChangeItem || typeof crypto.randomUUID !== "function") return;
    this.stopDemo();
    this.queueAttempt({
      attemptId: capture?.attemptId ?? crypto.randomUUID(),
      itemId: this.item.itemId,
      recordingId: capture?.recordingId ?? null,
      answer,
      action: "record",
      activeIntervals: capture?.intervals ?? this.context.clock.take(),
    });
  }

  private queueAttempt(input: AttemptInput): void {
    this.stopCapture();
    this.pending = input;
    void this.saveAttempt(false);
  }

  private retry(): void {
    if (!this.usable || this.saving) return;
    if (this.pending) void this.saveAttempt(true);
    else if (this.clip?.flow.phase === "upload-error") void this.clip.flow.submit();
    else if (this.clip?.flow.phase === "job-error") void this.clip.flow.queryJob();
  }

  private async saveAttempt(recover: boolean): Promise<void> {
    const input = this.pending;
    if (!input || this.saving) return;
    this.saving = true;
    this.message = "";
    this.render();
    const { child, session, signal } = this.context;
    try {
      const existing = recover
        ? (await readAttempts(session, signal)).find((entry) =>
            sameId(entry.attemptId, input.attemptId),
          )
        : undefined;
      const scoped = await boundChild(signal, child);
      if (existing && !matchesAttempt(existing, input))
        throw new PracticeError("本次提交与已有练习记录不一致。", 409);
      const receipt =
        existing ?? (await writeAttempt(session, input, scoped.meta.csrfToken, signal));
      signal.throwIfAborted();
      if (this.disposed) return;
      this.pending = null;
      this.scenario.saved(receipt.attemptId);
      this.receipts.set(receipt.itemId.toLowerCase(), receipt);
      showAttempt(receipt);
    } catch (error: unknown) {
      if (signal.aborted || this.disposed) return;
      if (accessDenied(error)) {
        this.context.failAccess(error);
        return;
      }
      if (error instanceof PracticeError && [404, 409, 410, 422].includes(error.status))
        this.pending = null;
      this.message = practiceError(error);
    } finally {
      this.saving = false;
      this.render();
    }
  }

  private move(step: number): void {
    const items = this.context.content.items;
    const item = items[items.indexOf(this.item) + step];
    if (item) this.select(item);
  }

  private finish(): void {
    if (!this.canChangeItem) return;
    const href = completionHref(this.context.session.trainingSessionId, this.item.itemId);
    this.dispose();
    location.assign(href);
  }

  private select(item: PracticeItem): void {
    if (!this.canChangeItem || item === this.item) return;
    this.stopDemo();
    this.stopCapture();
    this.context.clock.take();
    this.message = "";
    this.unavailableDemo = false;
    this.item = item;
    this.showItem();
    ui.target.focus();
  }

  private rest(): void {
    if (!this.usable) return;
    this.paused = true;
    this.heldPointer = null;
    this.context.clock.setActive(false);
    this.stopDemo();
    this.scenario.stop();
    this.stopCapture();
    if (!this.pending) this.message = "";
    this.render();
    ui.resume.focus();
  }

  private resume(): void {
    if (!this.paused || this.disposed) return;
    this.paused = false;
    this.render();
    ui.target.focus();
  }

  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    this.context.clock.setActive(false);
    this.stopDemo();
    this.scenario.stop();
    this.stopCapture();
  }
}
