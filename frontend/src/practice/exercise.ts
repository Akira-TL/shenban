import { isUuid, sameId } from "../grants/api/primitives.ts";
import { RecordingFlow } from "../recording-upload/flow.ts";
import type { PracticeContent, PracticeItem } from "./api/catalog.ts";
import { matchesAttempt, readAttempts, writeAttempt } from "./api/sessions.ts";
import type {
  ActiveInterval,
  AttemptBinding,
  AttemptInput,
  PendingAttempt,
  TrainingAttempt,
  TrainingSession,
} from "./api/sessions.ts";
import {
  accessDenied,
  boundChild,
  PracticeError,
  practiceError,
  type ChildBinding,
} from "./api/transport.ts";
import type { PracticeClock } from "./clock.ts";
import { trainingLimitMessage, type PracticeDeadline } from "./deadline.ts";
import { Demonstration } from "./interactions/demonstration.ts";
import { PracticeDialog } from "./interactions/dialog.ts";
import {
  renderExercise,
  showRecordingRecovery,
  showWordSelection,
} from "./interactions/exercise-view.ts";
import { PracticeRestReminder } from "./interactions/rest-reminder.ts";
import { completionHref, feedbackHref, isArticulation, practiceHref } from "./routes.ts";
import { ScenarioEditor, type ScenarioRecording } from "./scenario-editor.ts";
import type { ScenarioDrafts } from "./scenarios/offline-cache.ts";
import { SentenceEditor } from "./sentence-editor.ts";
import { audioVolume, currentPreferences } from "./settings.ts";
import { showAttempt, showQuestion, ui, type ScenarioIllustrationLoader } from "./view.ts";

interface ExerciseContext {
  readonly child: ChildBinding;
  readonly content: PracticeContent;
  readonly session: TrainingSession;
  readonly attempts: readonly TrainingAttempt[];
  readonly signal: AbortSignal;
  readonly clock: PracticeClock;
  readonly deadline?: PracticeDeadline;
  readonly paused: boolean;
  readonly failAccess: (error: unknown) => void;
  readonly pending?: PendingAttempt;
  readonly scenarioDrafts?: ScenarioDrafts;
  readonly recoverScenario?: (error?: unknown) => boolean;
  readonly loadIllustration?: ScenarioIllustrationLoader;
}

interface CaptureAttempt {
  readonly binding: AttemptBinding;
  readonly flow: RecordingFlow;
  readonly wordBlockIds?: readonly string[];
  finished: boolean;
  intervals: readonly ActiveInterval[] | null;
  needsRecovery: boolean;
  submitWhenReady: boolean;
}

export class Exercise {
  private readonly receipts: Map<string, TrainingAttempt>;
  private readonly sentence: SentenceEditor;
  private readonly scenario: ScenarioEditor;
  private readonly dialog: PracticeDialog | null;
  private readonly reminder: PracticeRestReminder | null;
  private readonly stopWatchingDeadline: (() => void) | undefined;
  private item: PracticeItem;
  private clip: CaptureAttempt | null = null;
  private demo: Demonstration | null = null;
  private pending: AttemptInput | null = null;
  private saving = false;
  private heldPointer: number | null = null;
  private paused: boolean;
  private disposed = false;
  private limitApplied = false;
  private message = "";
  private unavailableDemo = false;
  private demoCompleted = false;
  private nextAfterFeedback: string | undefined;

  constructor(
    private readonly context: ExerciseContext,
    item: PracticeItem,
  ) {
    this.item = item;
    this.paused = context.paused;
    this.dialog = isArticulation(context.content.kind) ? new PracticeDialog(context.signal) : null;
    const preferences = this.dialog ? currentPreferences(context.child) : null;
    this.reminder = preferences?.remind
      ? new PracticeRestReminder(
          context.clock,
          preferences.minutes,
          () => this.canPractice,
          () => this.render(),
        )
      : null;
    if (context.pending && sameId(context.pending.input.itemId, item.itemId)) {
      this.pending = context.pending.input;
      this.nextAfterFeedback = context.pending.nextItemId;
      this.message = "这次练习的保存结果还待确认，可以查询并重试。";
    }
    this.receipts = new Map(context.attempts.map((entry) => [entry.itemId.toLowerCase(), entry]));
    this.sentence = new SentenceEditor(
      context.signal,
      () => this.stopDemo(),
      () => this.render(),
      (wordBlockIds) => this.submitAnswer({ wordBlockIds }),
    );
    this.scenario = new ScenarioEditor(context.signal, {
      drafts: context.scenarioDrafts,
      redraw: () => this.render(),
      online: {
        child: context.child,
        category: context.content.category,
        stopDemonstration: () => this.stopDemo(),
        submit: (answer, capture) => this.submitAnswer({ answer }, capture),
        recover: context.recoverScenario,
      },
    });
    const events = { signal: context.signal };
    const listen = (button: HTMLButtonElement, action: () => void) =>
      button.addEventListener("click", action, events);
    listen(ui.demo, () => this.playDemo(1));
    listen(ui.slow, () => this.playDemo(0.75));
    listen(ui.hintOpen, () => this.openHint());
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
    this.stopWatchingDeadline = context.deadline?.watch(context.signal, ui.exercise, () =>
      this.reachLimit(),
    );
  }

  get restingSessionId(): string | null {
    return this.paused ? this.context.session.trainingSessionId : null;
  }

  get pendingAttempt(): PendingAttempt | null {
    return this.pending
      ? {
          sessionId: this.context.child.sessionId,
          trainingSessionId: this.context.session.trainingSessionId,
          input: this.pending,
          nextItemId: this.nextAfterFeedback,
        }
      : null;
  }

  private get usable(): boolean {
    if (this.context.recoverScenario && !navigator.onLine) return false;
    return !this.disposed && !this.context.signal.aborted && !this.paused && !document.hidden;
  }

  private get deadlineReached(): boolean {
    return this.limitApplied || this.context.deadline?.reached === true;
  }

  private get canPractice(): boolean {
    return this.usable && !this.deadlineReached;
  }

  private get clipBusy(): boolean {
    return this.clip?.flow.phase === "checking" || this.clip?.flow.needsConfirmation === true;
  }

  private get canChangeItem(): boolean {
    return (
      this.canPractice && this.clip?.flow.phase !== "recording" && !this.clipBusy && !this.pending
    );
  }

  private get canChooseItem(): boolean {
    const phase = this.clip?.flow.phase;
    return (
      this.canChangeItem ||
      (this.context.content.kind === "syllables" &&
        this.canPractice &&
        !this.pending &&
        (phase === "recording" || phase === "review"))
    );
  }

  private get canRecord(): boolean {
    return (
      this.canPractice &&
      !this.pending &&
      !this.demo &&
      !this.sentence.playing &&
      !this.scenario.playing &&
      (this.context.content.kind !== "initials" || this.demoCompleted) &&
      (!this.clipBusy || this.clip?.flow.phase === "review") &&
      !!navigator.mediaDevices?.getUserMedia &&
      typeof AudioContext !== "undefined" &&
      typeof crypto.randomUUID === "function"
    );
  }

  private get canSubmitEmpty(): boolean {
    const clip = this.clip;
    return (
      this.canPractice && !!clip?.finished && clip.flow.phase === "interrupted" && !this.pending
    );
  }

  private showItem(): void {
    const { content, session } = this.context;
    const index = content.items.indexOf(this.item);
    const href = practiceHref(content.kind, { ...session, itemId: this.item.itemId });
    history.replaceState(history.state, "", href);
    showQuestion(
      content,
      this.item,
      index,
      session.taskInstanceId !== null,
      (item) => this.choose(item),
      () => this.openWords(),
      this.context.loadIllustration,
    );
    const attempt = this.receipts.get(this.item.itemId.toLowerCase());
    this.sentence.show(this.item, attempt?.wordBlockIds);
    this.scenario.show(this.item, attempt?.answer);
    showAttempt(attempt);
    this.render();
  }

  private render(): void {
    if (this.disposed || this.context.signal.aborted) return;
    if (!this.limitApplied && this.deadlineReached) {
      this.reachLimit();
      return;
    }
    const flow = this.clip?.flow;
    const recording = flow?.phase === "recording";
    const canNavigate = this.canChangeItem;
    const active =
      this.canPractice &&
      !this.pending &&
      this.clip?.intervals == null &&
      (canNavigate || flow?.phase === "review" || recording);
    this.context.clock.setActive(active);
    this.reminder?.update(active);
    renderExercise({
      content: this.context.content,
      item: this.item,
      flow,
      last: this.receipts.get(this.item.itemId.toLowerCase()),
      demo: this.demo,
      dialog: !!this.dialog,
      paused: this.paused,
      pending: !!this.pending,
      mediaPending: this.clip?.intervals != null,
      saving: this.saving,
      usable: this.usable,
      deadlineReached: this.limitApplied,
      holding: this.heldPointer !== null,
      canRecord: this.canRecord,
      canSubmitEmpty: this.canSubmitEmpty,
      clipBusy: this.clipBusy,
      canNavigate,
      canChooseItem: this.canChooseItem,
      demoCompleted: this.demoCompleted,
      unavailableDemo: this.unavailableDemo,
      message: this.message,
      reminder: this.limitApplied
        ? (this.context.deadline?.notice ?? trainingLimitMessage)
        : (this.reminder?.message ?? ""),
    });
    this.sentence.update(canNavigate && !recording);
    this.scenario.update(canNavigate && !recording);
  }

  private reachLimit(): void {
    if (this.limitApplied || this.disposed || this.context.signal.aborted) return;
    this.limitApplied = true;
    this.stopWatchingDeadline?.();
    const restoreFocus = this.paused || this.dialog?.opened;
    const focused = document.activeElement;
    this.paused = false;
    const pointer = this.heldPointer;
    this.heldPointer = null;
    if (pointer !== null && ui.hold.hasPointerCapture(pointer))
      ui.hold.releasePointerCapture(pointer);
    this.dialog?.close();
    this.stopDemo();
    if (this.clip?.intervals == null) this.stopCapture();
    this.render();
    if (
      !document.hidden &&
      (restoreFocus || (focused instanceof HTMLButtonElement && focused.disabled))
    )
      ui.finish.focus();
  }

  private stopDemo(): void {
    this.sentence.stop();
    this.scenario.stopPlayback();
    const demo = this.demo;
    this.demo = null;
    demo?.stop();
  }

  private playDemo(rate: number): void {
    if (!this.canChangeItem || !this.item.audioUrl) return;
    const restart = this.demo?.rate !== rate;
    this.stopDemo();
    this.message = "";
    if (restart) {
      const demo = new Demonstration(
        rate,
        () => this.render(),
        (result) => {
          if (this.demo !== demo) return;
          this.unavailableDemo = result === "failed";
          if (result === "completed") this.demoCompleted = true;
          if (this.unavailableDemo && this.dialog)
            this.message = "本题示范暂时无法播放。可以再听一次、休息或跳过本题。";
          this.stopDemo();
          this.render();
        },
      );
      this.demo = demo;
      this.unavailableDemo = false;
      demo.play(this.item.audioUrl, this.dialog ? audioVolume(this.context.child) : undefined);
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
    if (this.deadlineReached) return this.reachLimit();
    this.heldPointer = null;
    const flow = this.clip?.flow;
    if (!interrupted && this.usable && flow?.phase === "recording") {
      void flow.finish();
    } else {
      this.stopCapture();
      this.render();
    }
  }

  private async record(pointer: number | null = null): Promise<void> {
    if (this.deadlineReached) return this.reachLimit();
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
      this.context.deadline?.capture(() => this.reachLimit()),
      authorization,
    );
    this.clip = {
      binding,
      flow,
      wordBlockIds: this.item.kind === "sentence" ? this.sentence.blockIds : undefined,
      finished: false,
      intervals: null,
      needsRecovery: false,
      submitWhenReady: false,
    };
    const opening = flow.open();
    flow.prepare();
    await opening;
    if (this.deadlineReached) return this.reachLimit();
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
    if (this.deadlineReached && clip.intervals === null) return this.reachLimit();
    if (flow.phase === "encoding") clip.finished = true;
    if (flow.phase === "review" && clip.submitWhenReady) {
      clip.submitWhenReady = false;
      if (flow.fitsUpload) {
        this.submitRecording();
        return;
      }
    }
    if (this.dialog && flow.phase === "interrupted" && !clip.needsRecovery) {
      clip.needsRecovery = true;
      const reason = flow.message.includes("麦克风权限")
        ? "请检查麦克风授权，然后再试。"
        : flow.message;
      this.showRecovery(reason || "等你准备好，可以重新录一段。");
    }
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
        wordBlockIds: clip.wordBlockIds?.length ? clip.wordBlockIds : undefined,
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

  private stopCapture(preserveReceipt = false): void {
    const flow = this.clip?.flow;
    this.clip = null;
    if (!flow) return;
    if (
      !preserveReceipt &&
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
    this.nextAfterFeedback = undefined;
    this.message = "已停止本次录音。";
    this.render();
    ui.mic.focus();
  }

  private submitRecording(): void {
    const clip = this.clip;
    if (!this.canPractice || this.pending || clip?.flow.phase !== "review" || !clip.flow.fitsUpload)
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

  private submitAnswer(
    answer: { readonly answer: string } | { readonly wordBlockIds: readonly string[] },
    capture: ScenarioRecording | null = null,
  ): void {
    if (!this.canChangeItem || typeof crypto.randomUUID !== "function") return;
    this.stopDemo();
    this.queueAttempt({
      attemptId: capture?.attemptId ?? crypto.randomUUID(),
      itemId: this.item.itemId,
      recordingId: capture?.recordingId ?? null,
      ...answer,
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
    const { child, session, signal, recoverScenario } = this.context;
    try {
      const existing = recover
        ? (await readAttempts(session, signal)).find((entry) =>
            sameId(entry.attemptId, input.attemptId),
          )
        : undefined;
      const scoped = await boundChild(signal, child);
      if (!navigator.onLine && recoverScenario?.()) return;
      if (existing && !matchesAttempt(existing, input))
        throw new PracticeError("本次提交与已有练习记录不一致。", 409);
      const receipt =
        existing ?? (await writeAttempt(session, input, scoped.meta.csrfToken, signal));
      signal.throwIfAborted();
      if (this.disposed) return;
      this.pending = null;
      this.scenario.saved(receipt.attemptId, receipt.itemId, receipt.answer);
      this.receipts.set(receipt.itemId.toLowerCase(), receipt);
      showAttempt(receipt);
      const wantsFeedback = this.dialog !== null || this.context.content.kind === "sentences";
      if (wantsFeedback && !signal.aborted && input.action === "record") {
        if (receipt.recordingId && (receipt.status === "valid" || receipt.status === "unscored")) {
          const href = feedbackHref(
            receipt.trainingSessionId,
            receipt.attemptId,
            this.nextAfterFeedback,
          );
          this.dispose();
          location.assign(href);
          return;
        }
        if (this.dialog && receipt.status === "invalid") {
          this.nextAfterFeedback = undefined;
          this.showRecovery(
            receipt.reasons.includes("NO_AUDIO") || receipt.reasons.includes("SILENT_RECORDING")
              ? "这段录音没有检测到声音。"
              : receipt.failedRecordingJobId
                ? "服务暂时无法处理这段录音。"
                : "没有收到可用的录音。",
          );
        }
      }
    } catch (error: unknown) {
      if (signal.aborted || this.disposed) return;
      if (recoverScenario?.(error)) return;
      if (accessDenied(error)) {
        this.context.failAccess(error);
        return;
      }
      if (error instanceof PracticeError && [404, 409, 410, 422].includes(error.status))
        this.pending = null;
      if (error instanceof PracticeError && error.code === "TRAINING_LIMIT_REACHED")
        this.reachLimit();
      this.message = practiceError(error);
    } finally {
      this.saving = false;
      this.render();
    }
  }

  private move(step: number): void {
    const items = this.context.content.items;
    const item = items[items.indexOf(this.item) + step];
    if (item) this.choose(item);
  }

  private startFollowing(): void {
    if (this.context.content.kind === "initials" && !this.demoCompleted) {
      this.playDemo(1);
      ui.demo.focus();
    } else if (this.canRecord) void this.record();
    else this.render();
  }

  private openHint(): void {
    if (!this.dialog || !this.canChangeItem || !this.item.mouthHint) return;
    this.stopDemo();
    this.dialog.show(`${this.item.text} · 口型说明`, this.item.mouthHint, [
      { label: "返回", run: () => ui.hintOpen.focus() },
      {
        label:
          this.context.content.kind === "initials" && !this.demoCompleted ? "先听示范" : "开始跟读",
        run: () => this.startFollowing(),
        primary: true,
      },
    ]);
    this.render();
  }

  private openWords(): void {
    if (!this.dialog || !this.canChangeItem || this.context.content.kind !== "words") return;
    this.stopDemo();
    showWordSelection(this.dialog, this.context.content.items, this.item, (word) =>
      this.select(word),
    );
    this.render();
  }

  private choose(item: PracticeItem): void {
    if (item === this.item || !this.canChooseItem) return;
    if (!this.dialog || this.context.content.kind !== "syllables") {
      this.select(item);
      return;
    }
    const clip = this.clip;
    if (clip && (clip.flow.phase === "recording" || clip.flow.phase === "review")) {
      this.dialog.show(
        "结束录音再换题",
        `这段录音属于 ${this.item.text}。可以提交本题，或丢弃这段录音后再换题。`,
        [
          { label: "留在本题", run: () => ui.mic.focus() },
          {
            label: "取消本条并换题",
            run: () => {
              this.stopCapture();
              this.select(item);
            },
          },
          {
            label: "结束并评估",
            primary: true,
            run: () => {
              if (this.clip !== clip || !this.canPractice) return;
              this.nextAfterFeedback = item.itemId;
              if (clip.flow.phase === "recording") {
                clip.submitWhenReady = true;
                void clip.flow.finish();
              } else this.submitRecording();
            },
          },
        ],
      );
      return;
    }
    this.stopDemo();
    this.dialog.show(`切换到 ${item.text}`, "换题后会显示对应的字卡、标准示范和练习记录。", [
      { label: "取消", run: () => ui.target.focus() },
      { label: `练习 ${item.text}`, run: () => this.select(item), primary: true },
    ]);
    this.render();
  }

  private showRecovery(reason: string): void {
    if (!this.dialog || !this.canPractice) return;
    showRecordingRecovery(this.dialog, this.context.content.kind, reason, {
      skip: () => this.skip(),
      rest: () => this.rest(),
      demo: () => this.playDemo(1),
      record: () => this.startFollowing(),
    });
  }

  private finish(): void {
    if (!this.usable || (!this.deadlineReached && !this.canChangeItem)) return;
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
    this.demoCompleted = false;
    this.nextAfterFeedback = undefined;
    this.item = item;
    this.showItem();
    ui.target.focus();
  }

  private rest(): void {
    if (!this.canPractice) return;
    if (this.dialog && (this.saving || this.pending || this.clip?.intervals != null)) return;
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
    if (this.deadlineReached) return this.reachLimit();
    if (!this.paused || this.disposed) return;
    this.paused = false;
    this.reminder?.reset();
    this.render();
    ui.target.focus();
  }

  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    this.stopWatchingDeadline?.();
    this.reminder?.stop();
    this.dialog?.close();
    this.context.clock.setActive(false);
    this.stopDemo();
    this.scenario.dispose();
    this.stopCapture(this.deadlineReached);
  }
}
