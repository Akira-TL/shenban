import { action, el, icon } from "../../reading/ui/dom.ts";
import type { RecordingPhase } from "../../recording-upload/contracts.ts";
import { RecordingHold } from "../../recording-upload/hold.ts";
import { categoryLabels } from "../view.ts";
import { sampleMediaPath } from "./api.ts";
import type { CaptureAudio } from "./audio.ts";
import type { CaptureFlow } from "./flow.ts";
import { microphoneSettings } from "./microphone.ts";

function canStart(phase: RecordingPhase): boolean {
  return (
    phase === "ready" || phase === "interrupted" || phase === "cancelled" || phase === "failed"
  );
}

function time(durationMs: number): string {
  const minutes = String(Math.floor(durationMs / 60_000)).padStart(2, "0");
  const seconds = String(Math.floor(durationMs / 1000) % 60).padStart(2, "0");
  return `${minutes}:${seconds}.${Math.floor(durationMs / 100) % 10}`;
}

function microphoneLabel(phase: RecordingPhase): string {
  switch (phase) {
    case "checking":
      return "正在核对录音条件";
    case "starting":
      return "正在打开麦克风";
    case "recording":
      return "点击结束录音";
    case "interrupted":
      return "点击重新录音";
    case "unavailable":
      return "麦克风采集暂不可用";
    default:
      return "点击开始录音";
  }
}

export class FollowView {
  readonly element = el("section", undefined, "follow-view");
  private readonly progress = el("progress");
  private readonly progressText = el("span");
  private readonly category = el("p", undefined, "follow-category");
  private readonly word = el("h2", undefined, "follow-word");
  private readonly demo = action("", () => this.listen(), "capture-outline");
  private readonly demoLabel = el("span");
  private readonly wave = el("canvas", undefined, "follow-wave");
  private readonly clock = el("p", undefined, "follow-clock");
  private readonly mic = action("", () => this.clickMic(), "follow-mic", "microphone");
  private readonly micArea = el("div", undefined, "follow-mic-area");
  private readonly micLabel = el("p", undefined, "follow-mic-label");
  private readonly hint = el("p", undefined, "follow-hint");
  private readonly feedback = el("p", undefined, "capture-feedback");
  private readonly recovery = el("div", undefined, "follow-recovery surface");
  private readonly cancel = action("取消录音", () => this.cancelRecording(), "capture-outline");
  private readonly review = el("div", undefined, "follow-review");
  private readonly listenReview = action(
    "试听本段录音",
    () => this.previewRecording(),
    "capture-outline",
  );
  private readonly submitReview = action("提交并检查", () => this.submitRecording(), "primary");
  private readonly listenPrior = action(
    "试听已确认录音",
    () => this.previewPrior(),
    "capture-outline",
  );
  private readonly retry = action("重新核对录音条件", () => this.flow.retry(), "capture-outline");
  private readonly settings = el("details", undefined, "capture-details follow-settings");
  private readonly hold = new RecordingHold();
  private pointerId: number | null = null;
  private held = false;
  private ignoredClick: { pointerId: number; at: number } | null = null;
  private demoPath = "";
  private localReview: { readonly audio: Blob; readonly path: string } | null = null;
  private rendered = "";

  constructor(
    private readonly flow: CaptureFlow,
    private readonly audio: CaptureAudio,
    leave: () => void,
    events: AbortSignal,
  ) {
    const progress = el("div", undefined, "follow-progress");
    const progressLabel = el("div", undefined, "follow-progress-label");
    progressLabel.append("本次采集", this.progressText);
    this.progress.setAttribute("aria-label", "本次采集已确认题数");
    progress.append(progressLabel, this.progress);
    const card = el("div", undefined, "follow-card surface");
    this.demo.append(icon("speaker-high"), this.demoLabel);
    card.append(this.category, this.word, this.demo);
    this.wave.width = 700;
    this.wave.height = 90;
    this.wave.setAttribute("aria-hidden", "true");
    this.clock.setAttribute("aria-label", "录音时长");
    this.micArea.append(this.mic, this.micLabel, this.hint);
    this.feedback.setAttribute("role", "status");
    this.review.append(el("h3", "要检查这段录音吗？"));
    this.review.append(this.listenReview, this.submitReview);
    this.recovery.append(el("h3", "再录一次吧"), el("p", "靠近麦克风一点，在安静的地方自然地说。"));
    this.settings.append(
      el("summary", "查看设置指引"),
      el("p", microphoneSettings),
      el("p", "允许后可回来点按录音，也可以选择稍后继续。"),
    );
    const controls = el("div", undefined, "follow-controls");
    controls.append(
      this.wave,
      this.clock,
      this.micArea,
      this.review,
      this.feedback,
      this.recovery,
      this.listenPrior,
      this.cancel,
      this.retry,
      this.settings,
    );
    this.element.append(progress, card, controls, action("稍后继续", leave, "later follow-later"));
    this.bind(events);
  }

  private bind(signal: AbortSignal): void {
    const events = { signal };
    window.addEventListener("pointerdown", () => (this.ignoredClick = null), {
      capture: true,
      signal,
    });
    window.addEventListener(
      "click",
      (event) => {
        const ended = this.ignoredClick;
        if (!ended || event.detail === 0) return;
        if (performance.now() - ended.at > 500) {
          this.ignoredClick = null;
          return;
        }
        if ("pointerId" in event && event.pointerId !== ended.pointerId) return;
        this.ignoredClick = null;
        event.preventDefault();
        event.stopImmediatePropagation();
      },
      { capture: true, signal },
    );
    this.mic.addEventListener("pointerdown", (event) => this.press(event), events);
    this.mic.addEventListener("lostpointercapture", (event) => this.release(event, true), events);
    this.mic.addEventListener("contextmenu", (event) => event.preventDefault(), events);
    window.addEventListener("pointerup", (event) => this.release(event, false), events);
    window.addEventListener("pointercancel", (event) => this.release(event, true), events);
    window.addEventListener(
      "pointermove",
      (event) => {
        if (this.hold.move(event)) this.render();
      },
      events,
    );
    window.addEventListener(
      "blur",
      () => {
        if (this.flow.recording.phase === "recording") {
          this.resetGesture();
          this.flow.recording.interrupt("录音被打断，本段录音已丢弃。");
        }
      },
      events,
    );
  }

  resetGesture(): void {
    const pointer = this.pointerId;
    this.pointerId = null;
    this.hold.clear();
    this.held = false;
    if (pointer !== null && this.mic.hasPointerCapture(pointer))
      this.mic.releasePointerCapture(pointer);
  }

  private press(event: PointerEvent): void {
    if (!event.isPrimary || event.button !== 0) return;
    if (
      this.flow.quality ||
      this.hold.active ||
      this.audio.active ||
      !canStart(this.flow.recording.phase)
    )
      return;
    this.pointerId = event.pointerId;
    this.flow.recording.prepare();
    const delay = new Promise<void>((resolve) => setTimeout(resolve, 220));
    this.hold.begin(event, delay, () => {
      this.held = true;
      if (!this.hold.sliding) this.flow.start();
    });
    try {
      this.mic.setPointerCapture(event.pointerId);
    } catch {}
    this.render();
  }

  private release(event: PointerEvent, cancelled: boolean): void {
    const result = this.hold.release(event, cancelled);
    if (!result) return;
    const held = this.held;
    if (held || result === "discard") {
      this.ignoredClick = { pointerId: event.pointerId, at: performance.now() };
    }
    this.resetGesture();
    if (result === "discard") this.flow.recording.interrupt("已取消这段录音。", "cancelled");
    else if (held) void this.flow.recording.finish();
    this.render();
  }

  private clickMic(): void {
    if (this.audio.active || this.flow.quality || this.hold.active) return;
    if (this.flow.recording.phase === "recording") void this.flow.recording.finish();
    else if (this.flow.recording.phase === "starting") this.cancelRecording();
    else this.flow.start();
  }

  private cancelRecording(): void {
    this.resetGesture();
    this.releaseReview();
    this.flow.recording.interrupt("已取消这段录音。", "cancelled");
  }

  releaseReview(): void {
    if (!this.localReview) return;
    if (this.audio.active === this.localReview.path) this.audio.stop();
    URL.revokeObjectURL(this.localReview.path);
    this.localReview = null;
  }

  private previewRecording(): void {
    const audio = this.flow.recording.reviewAudio;
    if (!audio) return;
    if (audio !== this.localReview?.audio) {
      this.releaseReview();
      this.localReview = { audio, path: URL.createObjectURL(audio) };
    }
    this.audio.toggle(this.localReview.path, "本段录音", "pause");
  }

  private previewPrior(): void {
    const sample = this.flow.previous;
    if (sample && !this.listenPrior.disabled && !this.hold.active) {
      this.audio.toggle(sampleMediaPath(sample), "已确认录音", "pause");
    }
  }

  private submitRecording(): void {
    this.releaseReview();
    this.flow.submit();
  }

  private listen(): void {
    if (!this.demo.disabled && !this.hold.active && this.demoPath)
      this.audio.toggle(this.demoPath, "示范音");
  }

  private renderWave(): void {
    const { wave } = this;
    const drawing = wave.getContext("2d");
    if (!drawing) return;
    const center = wave.height / 2;
    drawing.clearRect(0, 0, wave.width, wave.height);
    drawing.fillStyle = "#a8b9fb";
    drawing.fillRect(0, center - 2, wave.width, 4);
    drawing.fillStyle = "#3c66d9";
    const width = wave.width / 31;
    const { levels } = this.flow.recording;
    const offset = 31 - levels.length;
    levels.forEach((amplitude, index) => {
      const height = Math.sqrt(Math.max(0, Math.min(amplitude, 1))) * wave.height;
      if (height > 0)
        drawing.fillRect((offset + index + 0.25) * width, center - height / 2, width / 2, height);
    });
  }

  render(): void {
    const { item, context, previous, recording } = this.flow;
    if (!item) return;
    const phase = recording.phase;
    if (phase !== "review") this.releaseReview();
    const { plan, collection } = context;
    const count = collection.confirmedItemIds.length;
    const duration = time(recording.durationMs);
    if (this.clock.textContent !== duration) this.clock.textContent = duration;
    this.renderWave();
    const frame = [
      item.itemId,
      phase,
      count,
      previous?.sampleId,
      this.hold.active,
      this.hold.sliding,
      this.audio.active,
      this.audio.paused,
      this.audio.message,
      recording.message,
    ].join("\n");
    if (this.rendered === frame) return;
    this.rendered = frame;
    const progress = `已确认 ${count} / ${plan.items.length} 题`;
    this.progress.max = plan.items.length;
    this.progress.value = count;
    this.progressText.textContent = progress;
    this.progress.setAttribute("aria-valuetext", progress);
    this.category.textContent = categoryLabels[item.category].label;
    this.word.textContent = item.text;
    this.demoPath = `/api/v1/contents/${item.contentVersionId}/assets/${item.audioAssetId}`;
    const isOpen = phase === "starting" || phase === "recording";
    const review = phase === "review";
    const denied = phase === "interrupted" && recording.message.includes("麦克风权限");
    const missingAudio =
      phase === "interrupted" &&
      /没有录到|没有收到音频帧|没有返回音频帧|没有可提交的录音/u.test(recording.message);
    this.demo.disabled = this.hold.active || !(canStart(phase) || review);
    this.demoLabel.textContent = this.audio.active === this.demoPath ? "停止示范" : "听示范";
    this.demo.setAttribute("aria-pressed", String(this.audio.active === this.demoPath));
    this.mic.disabled = Boolean(this.audio.active) || !(canStart(phase) || isOpen);
    this.mic.setAttribute(
      "aria-label",
      this.hold.active && isOpen ? "正在按住录音" : microphoneLabel(phase),
    );
    this.mic.dataset.recording = String(phase === "recording");
    this.micArea.hidden = review || phase === "encoding" || phase === "unavailable";
    this.micLabel.textContent = this.hold.sliding
      ? "松开取消"
      : this.hold.active && phase === "recording"
        ? "松开结束录音"
        : microphoneLabel(phase);
    this.hint.textContent =
      this.hold.active && isOpen
        ? "上滑可取消"
        : phase === "recording"
          ? "自然地说，读完就可以结束"
          : canStart(phase)
            ? "也可以按住录音"
            : "";
    this.review.hidden = !review;
    this.submitReview.disabled = !recording.fitsUpload;
    const previewing = this.audio.active === this.localReview?.path && !this.audio.paused;
    this.listenReview.textContent = previewing ? "暂停试听" : "试听本段录音";
    this.listenReview.setAttribute("aria-pressed", String(previewing));
    this.recovery.hidden = !missingAudio;
    const priorPlaying = Boolean(
      previous && this.audio.active === sampleMediaPath(previous) && !this.audio.paused,
    );
    this.listenPrior.hidden = !previous || !(canStart(phase) || review);
    this.listenPrior.disabled = isOpen || this.hold.active;
    this.listenPrior.textContent = priorPlaying ? "暂停已确认录音" : "试听已确认录音";
    this.listenPrior.setAttribute("aria-pressed", String(priorPlaying));
    this.cancel.hidden = !isOpen && !review && phase !== "encoding";
    this.cancel.textContent = review ? "丢弃这段录音" : "取消录音";
    this.retry.hidden = phase !== "unavailable";
    this.settings.hidden = !denied;
    if (!denied) this.settings.open = false;
    this.clock.hidden = phase !== "recording" && phase !== "encoding" && !review;
    const message =
      this.audio.message ||
      (denied ? "请先允许使用麦克风。" : recording.message) ||
      (previous ? "原录音会保留到你确认新的录音。" : "");
    if (this.feedback.textContent !== message) this.feedback.textContent = message;
  }
}
