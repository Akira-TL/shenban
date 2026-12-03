import type { ConfirmationContext } from "../expression-confirmation/workspace.ts";
import type { Confirmed } from "../state.ts";
import { readPlaybackChoice } from "../personal-voice/api.ts";
import { isStandardPreset } from "../personal-voice/presets.ts";
import { elements } from "../view.ts";
import {
  playbackIdentity,
  playbackStandard,
  PlaybackVoiceUnavailable,
  reportPlayback,
  requestPlayback,
  type PlaybackBinding,
  type PlaybackEvent,
  type PlaybackEventType,
  type PlaybackStatus,
  type PlaybackVoice,
} from "./api.ts";
import {
  dismissDevicePlayback,
  playbackDevices,
  readDevicePlayback,
  requestDevice,
  sendDeviceCommand,
  type DeviceAction,
  type DeviceCommand,
  type DevicePlayback,
} from "./device-api.ts";
import "./style.css";
import { readPlaybackWaveform, type PlaybackWaveform } from "./waveform.ts";

type Stage =
  | PlaybackStatus
  | "loading"
  | "unavailable"
  | "ready"
  | "requesting"
  | "changing"
  | "uncertain"
  | "device_pending"
  | "device_unknown"
  | "device_disconnected"
  | "device_unavailable"
  | "device_cancelled";

interface Run {
  readonly model: Confirmed;
  readonly context: ConfirmationContext;
  readonly controller: AbortController;
  readonly events: PlaybackEvent[];
  stage: Stage;
  preset: PlaybackVoice | null;
  useStandard: boolean;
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
  deviceId: string | null;
  device: DevicePlayback | null;
  command: DeviceCommand | null;
  poll: ReturnType<typeof setTimeout> | undefined;
  pollGeneration: number;
  stopOnReady: boolean;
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
  device_pending: "正在等待外接设备的实际播报回执。",
  device_unknown: "外接设备的实际播报状态暂无法核实。",
  device_disconnected: "外接设备已断开。已确认文字仍可展示。",
  device_unavailable: "当前没有可用的外接播报通道。可以选择手机播放。",
  device_cancelled: "外接播报申请已取消，设备尚未收到启动指令。",
};

function terminal(stage: Stage): boolean {
  return stage === "ended" || stage === "stopped" || stage === "failed";
}

function deviceSettled(attempt: DevicePlayback): boolean {
  return (
    terminal(attempt.status) ||
    attempt.delivery === "unavailable" ||
    attempt.delivery === "cancelled"
  );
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
  private readonly output = document.querySelector<HTMLSelectElement>("#product-playback-output")!;
  private readonly outputField = document.querySelector<HTMLElement>(
    "#product-playback-output-field",
  )!;
  private readonly phone = document.querySelector<HTMLButtonElement>("#product-playback-phone")!;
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
    this.stopButton.addEventListener("click", () => {
      const run = this.run;
      if (this.live(run) && run.device) void this.deviceCommand(run, "stop");
      else this.stop("stopped");
    });
    this.output.addEventListener("change", () => {
      const run = this.run;
      if (!this.live(run) || this.output.disabled) return;
      this.selectOutput(run, this.output.value === "phone" ? null : this.output.value);
    });
    this.phone.addEventListener("click", () => {
      const run = this.run;
      if (!this.live(run) || this.phone.hidden) return;
      const unsettled = run.device && !deviceSettled(run.device);
      if (unsettled && run.device && run.csrf) dismissDevicePlayback(run.device, run.csrf);
      this.selectOutput(run, null);
      run.note = unsettled ? "设备停播回执待核对。点播报会使用手机扬声器。" : "已选择手机扬声器。";
      this.paint();
    });
    this.standard.addEventListener("click", () => {
      const run = this.run;
      if (!this.live(run) || this.standard.hidden) return;
      run.useStandard = true;
      this.selectOutput(run, run.deviceId);
      void this.load(run);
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
    this.audio.addEventListener("error", () => {
      if (!this.run?.deviceId) this.stop("failed");
    });
    this.audio.addEventListener("timeupdate", () => this.paint());
    this.audio.addEventListener("loadedmetadata", () => this.paint());
    document.addEventListener("visibilitychange", () => {
      const run = this.run;
      if (!this.live(run) || !run.deviceId) return;
      if (document.hidden) {
        run.stopOnReady = true;
        if (run.device && !deviceSettled(run.device)) void this.deviceCommand(run, "stop");
      } else if (run.device && !deviceSettled(run.device)) {
        void this.pollDevice(run);
      }
    });
    window.addEventListener("pagehide", () => this.clear());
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
      useStandard: false,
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
      deviceId: null,
      device: null,
      command: null,
      poll: undefined,
      pollGeneration: 0,
      stopOnReady: false,
    };
    this.run = run;
    void this.load(run);
    void this.loadOutputs(run);
  }

  clear(): void {
    const run = this.run;
    this.run = null;
    const position = run ? this.position(run) : 0;
    this.release();
    this.panel.hidden = true;
    this.standard.hidden = true;
    this.outputField.hidden = true;
    this.phone.hidden = true;
    this.showCardControl(false);
    if (!run) return;
    this.haltPolling(run);
    run.controller.abort();
    if (run.device && run.csrf) {
      if (!deviceSettled(run.device)) dismissDevicePlayback(run.device, run.csrf);
    } else if (
      !run.deviceId &&
      run.playbackId &&
      run.binding &&
      run.csrf &&
      !terminal(run.stage) &&
      !run.closing
    ) {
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
    } else if (run.deviceId) {
      if (run.stage === "playing" || run.stage === "paused") {
        await this.deviceCommand(run, run.stage === "playing" ? "pause" : "resume");
      } else if (
        run.device &&
        (run.stage === "device_unknown" || run.stage === "device_disconnected")
      ) {
        if (run.device.delivery === "reserved" && run.command?.action === "start") {
          await this.deviceCommand(run, "start");
        } else {
          await this.pollDevice(run);
        }
      } else if (
        run.stage === "ready" ||
        run.stage === "device_unavailable" ||
        run.stage === "device_cancelled" ||
        terminal(run.stage)
      ) {
        await this.start(run);
      }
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

  private async load(run: Run): Promise<void> {
    run.stage = "loading";
    run.preset = null;
    run.note = "";
    this.paint();
    try {
      const signal = run.controller.signal;
      const preset = run.useStandard
        ? await playbackStandard(run.context, signal)
        : await readPlaybackChoice(run.context.childId, signal);
      if (!this.live(run)) return;
      run.preset = preset;
      run.stage = preset ? "ready" : "unavailable";
      if (run.useStandard) {
        run.note = preset ? "已选本次使用标准音色。点播报后开始播放。" : "当前没有可用的标准音色。";
      }
      this.paint();
    } catch {
      if (!this.live(run)) return;
      run.stage = "unavailable";
      if (run.useStandard) run.note = "暂时无法核对标准音色，可以重新检查。";
      this.paint();
    }
  }

  private async loadOutputs(run: Run): Promise<void> {
    this.output.replaceChildren(new Option("手机扬声器", "phone"));
    try {
      const devices = await playbackDevices(run.context.childId, run.controller.signal);
      if (!this.live(run)) return;
      for (const device of devices)
        this.output.add(new Option(`${device.name} · ${device.identifierSuffix}`, device.deviceId));
      this.outputField.hidden = devices.length === 0;
    } catch {
      if (this.live(run)) this.outputField.hidden = true;
    }
  }

  private selectOutput(run: Run, deviceId: string | null): void {
    this.haltPolling(run);
    run.deviceId = deviceId;
    run.device = null;
    run.command = null;
    run.playbackId = null;
    run.requestKey = null;
    run.note = "";
    run.stage = run.preset ? "ready" : "unavailable";
    this.output.value = deviceId ?? "phone";
    this.paint();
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
    run.device = null;
    run.command = null;
    run.stopOnReady = false;
    this.haltPolling(run);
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
      if (run.deviceId) {
        const accepted = await requestDevice(
          run.binding,
          run.deviceId,
          run.requestKey,
          run.csrf,
          run.controller.signal,
        );
        if (!this.live(run)) return;
        run.playbackId = accepted.playbackId;
        run.requestKey = null;
        this.useDeviceReceipt(run, accepted);
        if (accepted.delivery === "reserved") {
          await this.deviceCommand(run, run.stopOnReady || document.hidden ? "stop" : "start");
        } else if (!deviceSettled(accepted)) {
          this.schedulePoll(run);
        }
        return;
      }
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
    } catch (error) {
      if (!this.live(run)) return;
      if (error instanceof PlaybackVoiceUnavailable && (!run.playbackId || !run.deviceId)) {
        run.preset = null;
        run.requestKey = null;
        run.note = error.message;
        if (run.playbackId) this.stop("failed");
        else {
          run.stage = "unavailable";
          this.paint();
        }
        return;
      }
      if (run.deviceId) {
        run.stage = run.device ? "device_unknown" : "device_unavailable";
        this.paint();
        return;
      }
      if (run.playbackId) {
        this.stop("failed");
        return;
      }
      run.stage = "ready";
      run.note = "还未核对到播放请求。可以重试。";
      this.paint();
    }
  }

  private haltPolling(run: Run): void {
    clearTimeout(run.poll);
    run.poll = undefined;
    run.pollGeneration += 1;
  }

  private schedulePoll(run: Run): void {
    clearTimeout(run.poll);
    if (!this.live(run) || !run.device || deviceSettled(run.device) || document.hidden) return;
    run.poll = setTimeout(() => {
      void this.pollDevice(run);
    }, 1600);
  }

  private useDeviceReceipt(run: Run, received: DevicePlayback): void {
    if (run.device && received.revision < run.device.revision) return;
    run.device = received;
    run.note =
      received.commandState === "rejected" && received.delivery === "confirmed"
        ? "设备拒绝了这次控制请求，显示最近一次已确认状态。"
        : "";
    if (terminal(received.status)) run.stage = received.status;
    else if (received.delivery === "unavailable") run.stage = "device_unavailable";
    else if (received.delivery === "cancelled") run.stage = "device_cancelled";
    else if (received.connection === "disconnected") run.stage = "device_disconnected";
    else if (received.delivery === "unknown") run.stage = "device_unknown";
    else if (received.delivery === "reserved" && run.command?.action === "start")
      run.stage = "device_unknown";
    else if (
      received.delivery === "confirmed" &&
      received.connection === "connected" &&
      (received.status === "playing" || received.status === "paused")
    )
      run.stage = received.status;
    else run.stage = "device_pending";
    this.paint();
  }

  private async pollDevice(run: Run): Promise<void> {
    const device = run.device;
    const binding = run.binding;
    if (!this.live(run) || !device || !binding || deviceSettled(device)) return;
    this.haltPolling(run);
    const generation = run.pollGeneration;
    try {
      const received = await readDevicePlayback(device, binding, run.controller.signal);
      if (!this.live(run) || generation !== run.pollGeneration) return;
      this.useDeviceReceipt(run, received);
    } catch {
      if (!this.live(run) || generation !== run.pollGeneration) return;
      run.stage = "device_unknown";
      run.note = "";
      this.paint();
    } finally {
      if (generation === run.pollGeneration) this.schedulePoll(run);
    }
  }

  private async deviceCommand(run: Run, action: DeviceAction): Promise<void> {
    const device = run.device;
    const binding = run.binding;
    const csrf = run.csrf;
    if (!this.live(run) || !device || !binding || !csrf || deviceSettled(device)) return;
    this.haltPolling(run);
    const generation = run.pollGeneration;
    const command =
      run.command?.action === action && run.command.expectedRevision === device.revision
        ? run.command
        : { commandId: crypto.randomUUID(), action, expectedRevision: device.revision };
    run.command = command;
    run.stage = "device_pending";
    run.note = action === "stop" ? "正在核对设备停播回执…" : "";
    this.paint();
    try {
      const received = await sendDeviceCommand(
        device,
        binding,
        command,
        csrf,
        run.controller.signal,
      );
      if (!this.live(run) || generation !== run.pollGeneration) return;
      run.command = null;
      this.useDeviceReceipt(run, received);
    } catch {
      if (!this.live(run) || generation !== run.pollGeneration) return;
      run.stage = "device_unknown";
      run.note = "";
      this.paint();
    } finally {
      if (generation === run.pollGeneration) this.schedulePoll(run);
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
    let reportFailure = false;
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
    } catch (error) {
      if (!this.live(run)) return;
      const denied = run.events[0];
      if (
        error instanceof PlaybackVoiceUnavailable &&
        (denied?.type === "started" || denied?.type === "resumed")
      ) {
        run.position = this.position(run);
        run.preset = null;
        run.note = error.message;
        run.closing = true;
        run.expectedStart = null;
        run.events.splice(0, run.events.length, {
          eventId: crypto.randomUUID(),
          type: "failed",
          positionMs: run.position,
        });
        this.release();
        reportFailure = true;
        return;
      }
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
      if (reportFailure && this.live(run)) void this.report(run);
    }
  }

  private paint(): void {
    const run = this.run;
    if (!this.live(run)) return;
    this.panel.hidden = false;
    const voice = run.preset;
    const voiceLabel =
      voice && ["ready", "playing", "paused"].includes(run.stage)
        ? `${voice.kind === "preset" ? "普通话预设" : "专属声线"}「${voice.label}」`
        : "";
    this.status.textContent = [run.note || statusText[run.stage], voiceLabel]
      .filter(Boolean)
      .join(" · ");
    this.status.hidden = !this.status.textContent;
    const device = run.device;
    const length = device ? (device.durationMs ?? 0) / 1000 : this.audio.duration;
    this.duration.hidden = !Number.isFinite(length) || length <= 0;
    if (!this.duration.hidden)
      this.duration.textContent =
        clock(device ? device.positionMs / 1000 : this.audio.currentTime) + " / " + clock(length);
    elements.speak.hidden = false;
    elements.speak.disabled =
      run.stage === "loading" ||
      run.stage === "requesting" ||
      run.stage === "changing" ||
      run.stage === "device_pending";
    elements.speakLabel.textContent =
      run.stage === "playing"
        ? "暂停播报"
        : run.stage === "paused"
          ? "继续播报"
          : run.stage === "uncertain"
            ? "核对播放回执"
            : run.stage === "device_unknown" && device
              ? "核对设备回执"
              : run.stage === "device_disconnected"
                ? "重新查询设备"
                : run.stage === "device_pending"
                  ? "等待设备回执"
                  : run.stage === "unavailable"
                    ? "重新检查声线"
                    : run.deviceId
                      ? "通过外接设备播报"
                      : "通过手机播报";
    this.stopButton.hidden = device
      ? deviceSettled(device)
      : !(run.stage === "playing" || run.stage === "paused");
    this.phone.hidden =
      !run.deviceId ||
      ["loading", "playing", "paused", "requesting", "device_pending"].includes(run.stage);
    this.output.disabled =
      [
        "loading",
        "playing",
        "paused",
        "requesting",
        "changing",
        "uncertain",
        "device_pending",
      ].includes(run.stage) || Boolean(device && !deviceSettled(device));
    this.standard.hidden =
      run.useStandard ||
      (voice?.kind === "preset" && isStandardPreset(voice)) ||
      !["unavailable", "ready", "failed", "device_unavailable"].includes(run.stage) ||
      Boolean(run.deviceId && (run.requestKey || (device && !deviceSettled(device))));
    this.showCardControl(run.stage === "playing" || run.stage === "paused", run);
    this.draw(run.stage === "playing" && !run.deviceId);
  }
}
