import type { ConfirmationContext } from "../expression-confirmation/workspace.ts";
import type { Confirmed } from "../state.ts";
import { readPlaybackChoice } from "../personal-voice/api.ts";
import { elements } from "../view.ts";
import {
  playbackIdentity,
  playbackPreset,
  reportPlayback,
  requestPlayback,
  type PlaybackBinding,
  type PlaybackEvent,
  type PlaybackEventType,
  type PlaybackStatus,
  type PlaybackVoice,
} from "./api.ts";
import "./style.css";
import { readPlaybackWaveform, type PlaybackWaveform } from "./waveform.ts";

type Stage =
  PlaybackStatus | "loading" | "unavailable" | "ready" | "requesting" | "changing" | "uncertain";

interface Run {
  readonly model: Confirmed;
  readonly context: ConfirmationContext;
  readonly controller: AbortController;
  readonly events: PlaybackEvent[];
  stage: Stage;
  preset: PlaybackVoice | null;
  binding: PlaybackBinding | null;
  csrf: string | null;
  playbackId: string | null;
  requestKey: string | null;
  expectedStart: "started" | "resumed" | null;
  heard: boolean;
  closing: boolean;
  reporting: boolean;
  position: number;
  lastRevision: number;
  note: string;
}

const statusText: Record<Stage, string> = {
  loading: "正在读取可用的播报声线…",
  unavailable: "当前所选声线不可用。可以保留文字，或改用标准音色。",
  ready: "",
  requesting: "正在申请播报…",
  changing: "正在核对音频状态…",
  playing: "正在播报",
  paused: "播报已暂停",
  ended: "播报完成",
  stopped: "播报已停止",
  failed: "这次音频无法播放。已确认文字仍可展示。",
  uncertain: "本地音频已停止，服务器回执待核对。",
};

function terminal(stage: Stage): boolean {
  return stage === "ended" || stage === "stopped" || stage === "failed";
}

function clock(seconds: number): string {
  const whole = Math.max(0, Math.floor(seconds));
  return (
    Math.floor(whole / 60)
      .toString()
      .padStart(2, "0") +
    ":" +
    (whole % 60).toString().padStart(2, "0")
  );
}

export class PlaybackControls {
  private readonly audio = document.querySelector<HTMLAudioElement>("#product-playback-audio")!;
  private readonly panel = document.querySelector<HTMLElement>("#product-playback-details")!;
  private readonly status = document.querySelector<HTMLElement>("#product-playback-status")!;
  private readonly duration = document.querySelector<HTMLElement>("#product-playback-time")!;
  private readonly stopButton = document.querySelector<HTMLButtonElement>("#stop-playback")!;
  private readonly standard = document.querySelector<HTMLButtonElement>(
    "#product-playback-standard",
  )!;
  private readonly meter = document.querySelector<HTMLElement>("#product-playback-waveform")!;
  private readonly bars = Array.from({ length: 15 }, () => document.createElement("span"));
  private readonly reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  private samples: PlaybackWaveform | null = null;
  private url: string | null = null;
  private frame = 0;
  private run: Run | null = null;

  constructor(
    private readonly model: () => Confirmed | null,
    private readonly context: () => ConfirmationContext | null,
  ) {
    this.meter.append(...this.bars);
    elements.confirmed.addEventListener("click", () => this.toggleCard());
    elements.confirmed.addEventListener("keydown", (event) => {
      if (
        (event.key === "Enter" || event.key === " ") &&
        elements.confirmed.getAttribute("role") === "button"
      ) {
        event.preventDefault();
        this.toggleCard();
      }
    });
    this.stopButton.addEventListener("click", () => this.stop("stopped"));
    this.standard.addEventListener("click", () => {
      const run = this.run;
      if (!this.live(run) || this.standard.hidden) return;
      run.requestKey = null;
      void this.load(run, true);
    });
    this.audio.addEventListener("playing", () => {
      const run = this.run;
      if (!this.live(run) || run.closing || !run.expectedStart) return;
      const event = run.expectedStart;
      run.expectedStart = null;
      run.heard = true;
      this.enqueue(run, event);
    });
    this.audio.addEventListener("pause", () => {
      const run = this.run;
      if (!this.live(run) || !run.heard || run.closing || this.audio.ended) return;
      this.enqueue(run, "paused");
    });
    this.audio.addEventListener("ended", () => {
      const run = this.run;
      if (!this.live(run) || !run.heard || run.closing) return;
      run.closing = true;
      this.enqueue(run, "ended");
    });
    this.audio.addEventListener("error", () => this.stop("failed"));
    this.audio.addEventListener("timeupdate", () => this.paint());
    this.audio.addEventListener("loadedmetadata", () => this.paint());
  }

  sync(): void {
    if (this.live(this.run)) {
      this.paint();
      return;
    }
    this.clear();
    const model = this.model();
    const context = this.context();
    if (!model?.receipt || !model.expressionSessionId || !context) return;
    const run: Run = {
      model,
      context,
      controller: new AbortController(),
      events: [],
      stage: "loading",
      preset: null,
      binding: null,
      csrf: null,
      playbackId: null,
      requestKey: null,
      expectedStart: null,
      heard: false,
      closing: false,
      reporting: false,
      position: 0,
      lastRevision: 1,
      note: "",
    };
    this.run = run;
    void this.load(run);
  }

  clear(): void {
    const run = this.run;
    this.run = null;
    const position = run ? this.position(run) : 0;
    this.release();
    this.panel.hidden = true;
    this.standard.hidden = true;
    this.showCardControl(false);
    if (!run) return;
    run.controller.abort();
    if (run.playbackId && run.binding && run.csrf && !terminal(run.stage) && !run.closing) {
      void reportPlayback(
        run.playbackId,
        run.binding,
        { eventId: crypto.randomUUID(), type: "stopped", positionMs: position },
        run.csrf,
        AbortSignal.timeout(5000),
      ).catch(() => {});
    }
  }

  async toggle(): Promise<void> {
    const run = this.run;
    if (!this.live(run) || elements.speak.disabled) return;
    if (run.stage === "unavailable") {
      await this.load(run);
    } else if (run.stage === "uncertain") {
      await this.report(run);
    } else if (run.stage === "playing") {
      run.stage = "changing";
      this.paint();
      this.audio.pause();
    } else if (run.stage === "paused") {
      await this.playAudio(run, "resumed");
    } else if (run.stage === "ready" || terminal(run.stage)) {
      await this.start(run);
    }
  }

  private toggleCard(): void {
    if (this.run?.stage === "playing" || this.run?.stage === "paused") void this.toggle();
  }

  private showCardControl(enabled: boolean, run?: Run): void {
    const card = elements.confirmed;
    card.classList.toggle("playback-card-control", enabled);
    if (enabled && run) {
      card.tabIndex = 0;
      card.setAttribute("role", "button");
      card.setAttribute(
        "aria-label",
        run.model.text + "，" + (run.stage === "playing" ? "暂停播报" : "继续播报"),
      );
    } else {
      for (const attribute of ["tabindex", "role", "aria-label"]) card.removeAttribute(attribute);
    }
  }

  private live(run: Run | null): run is Run {
    if (!run || this.run !== run || this.model() !== run.model || run.controller.signal.aborted)
      return false;
    const current = this.context();
    return current?.childId === run.context.childId && current.sessionId === run.context.sessionId;
  }

  private async load(run: Run, useStandard = false): Promise<void> {
    run.stage = "loading";
    run.note = "";
    this.paint();
    try {
      const signal = run.controller.signal;
      const preset = useStandard
        ? await playbackPreset(run.context, signal)
        : await readPlaybackChoice(run.context.childId, signal);
      if (!this.live(run)) return;
      run.preset = preset;
      run.stage = preset ? "ready" : "unavailable";
      if (useStandard) {
        run.note = preset ? "已选本次使用标准音色。点播报后开始播放。" : "当前没有可用的标准音色。";
      }
      this.paint();
    } catch {
      if (!this.live(run)) return;
      run.preset = null;
      run.stage = "unavailable";
      this.paint();
    }
  }

  private async start(run: Run): Promise<void> {
    const confirmed = run.model.receipt;
    const expressionId = run.model.expressionSessionId;
    if (!confirmed || !expressionId || !run.preset) return;
    run.stage = "requesting";
    run.note = "";
    run.position = 0;
    run.heard = false;
    run.closing = false;
    run.lastRevision = 1;
    run.playbackId = null;
    run.binding = {
      childId: run.context.childId,
      expressionId,
      confirmedRevision: confirmed.confirmedRevision,
      preset: run.preset,
    };
    run.requestKey ??= crypto.randomUUID();
    this.paint();
    try {
      const account = await playbackIdentity(run.context, run.controller.signal);
      if (!this.live(run)) return;
      run.csrf = account.csrfToken;
      const accepted = await requestPlayback(
        run.binding,
        run.requestKey,
        run.csrf,
        run.controller.signal,
      );
      if (!this.live(run)) return;
      run.playbackId = accepted.playbackId;
      run.requestKey = null;
      const samples = await readPlaybackWaveform(accepted.audioUrl, run.controller.signal);
      await playbackIdentity(run.context, run.controller.signal);
      if (!this.live(run) || run.closing) return;
      this.samples = samples;
      this.url = URL.createObjectURL(samples.blob);
      this.audio.src = this.url;
      await this.playAudio(run, "started");
    } catch {
      if (!this.live(run)) return;
      if (run.playbackId) {
        this.stop("failed");
        return;
      }
      run.stage = "ready";
      run.note = "还未核对到播放请求。可以重试。";
      this.paint();
    }
  }

  private async playAudio(run: Run, event: "started" | "resumed"): Promise<void> {
    run.expectedStart = event;
    run.stage = "changing";
    this.paint();
    try {
      await this.audio.play();
    } catch {
      if (this.live(run)) this.stop("failed");
    }
  }

  private stop(type: "stopped" | "failed"): void {
    const run = this.run;
    if (!this.live(run) || !run.playbackId || run.closing || terminal(run.stage)) return;
    run.closing = true;
    run.expectedStart = null;
    this.enqueue(run, type);
    this.release();
  }

  private release(): void {
    this.audio.pause();
    if (this.audio.hasAttribute("src")) {
      this.audio.removeAttribute("src");
      this.audio.load();
    }
    if (this.url) URL.revokeObjectURL(this.url);
    this.url = null;
    this.samples = null;
    this.draw(false);
  }

  private draw(enabled: boolean): void {
    this.meter.hidden = !enabled || !this.samples || this.reduceMotion.matches;
    if (this.meter.hidden) {
      if (this.frame) window.cancelAnimationFrame(this.frame);
      this.frame = 0;
    } else if (!this.frame) this.frame = window.requestAnimationFrame(() => this.renderSamples());
  }

  private renderSamples(): void {
    this.frame = 0;
    const samples = this.samples;
    if (
      !samples ||
      !this.live(this.run) ||
      this.run.stage !== "playing" ||
      this.reduceMotion.matches
    )
      return;
    const index = Math.floor(this.audio.currentTime / samples.interval);
    this.bars.forEach((bar, offset) => {
      const sample = samples.amplitudes[index - this.bars.length + offset + 1] ?? 0;
      bar.style.setProperty("--amplitude", String(Math.min(1, 0.07 + sample * 5)));
    });
    this.draw(true);
  }

  private position(run: Run): number {
    const elapsed = this.audio.currentTime;
    return Math.max(run.position, Number.isFinite(elapsed) ? Math.floor(elapsed * 1000) : 0);
  }

  private enqueue(run: Run, type: PlaybackEventType): void {
    run.position = this.position(run);
    run.events.push({ eventId: crypto.randomUUID(), type, positionMs: run.position });
    run.stage = "changing";
    this.paint();
    void this.report(run);
  }

  private async report(run: Run): Promise<void> {
    if (run.reporting || !run.binding || !run.csrf || !run.playbackId) return;
    run.reporting = true;
    try {
      while (this.live(run) && run.events.length) {
        const event = run.events[0]!;
        const acknowledged = await reportPlayback(
          run.playbackId,
          run.binding,
          event,
          run.csrf,
          run.controller.signal,
        );
        if (!this.live(run)) return;
        if (acknowledged.revision <= run.lastRevision) throw new Error("播放回执版本未更新。");
        run.lastRevision = acknowledged.revision;
        run.events.shift();
        run.stage = run.events.length ? "changing" : acknowledged.status;
        if (terminal(run.stage)) this.release();
        this.paint();
      }
    } catch {
      if (!this.live(run)) return;
      if (!run.closing) {
        run.closing = true;
        run.position = this.position(run);
        run.events.push({
          eventId: crypto.randomUUID(),
          type: "stopped",
          positionMs: run.position,
        });
      }
      this.release();
      run.stage = "uncertain";
      this.paint();
    } finally {
      run.reporting = false;
    }
  }

  private paint(): void {
    const run = this.run;
    if (!this.live(run)) return;
    this.panel.hidden = false;
    this.status.textContent = run.note || statusText[run.stage];
    this.status.hidden = !this.status.textContent;
    const length = this.audio.duration;
    this.duration.hidden = !Number.isFinite(length) || length <= 0;
    if (!this.duration.hidden)
      this.duration.textContent = clock(this.audio.currentTime) + " / " + clock(length);
    elements.speak.hidden = false;
    elements.speak.disabled =
      run.stage === "loading" || run.stage === "requesting" || run.stage === "changing";
    elements.speakLabel.textContent =
      run.stage === "playing"
        ? "暂停播报"
        : run.stage === "paused"
          ? "继续播报"
          : run.stage === "uncertain"
            ? "核对播放回执"
            : run.stage === "unavailable"
              ? "重新检查声线"
              : "通过手机播报";
    this.stopButton.hidden = !(run.stage === "playing" || run.stage === "paused");
    this.standard.hidden =
      run.stage !== "unavailable" && !(run.stage === "ready" && run.preset?.kind === "personal");
    this.showCardControl(run.stage === "playing" || run.stage === "paused", run);
    this.draw(run.stage === "playing");
  }
}
