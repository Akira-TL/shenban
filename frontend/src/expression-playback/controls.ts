import { watchOfflineInvalidation } from "../child-context/offline-access.ts";
import type { ConfirmationContext } from "../expression-confirmation/workspace.ts";
import { sameId } from "../grants/api/primitives.ts";
import { MemberInvitationError } from "../member-invitations/http.ts";
import type { Confirmed } from "../state.ts";
import { readPlaybackChoice } from "../personal-voice/api.ts";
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
import {
  clock,
  deviceSettled,
  presentation,
  terminal,
  type Revocation,
  type Stage,
} from "./presentation.ts";
import "./style.css";
import { expressionIcon } from "../expression-confirmation/stage.ts";
import { mountPlaybackLayout } from "./layout.ts";
import { readPlaybackWaveform, type PlaybackWaveform } from "./waveform.ts";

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
  revocation: Revocation | null;
  voiceEpoch: number;
  phoneRequest: AbortController | null;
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
  private readonly bars = Array.from({ length: 28 }, () => document.createElement("span"));
  private readonly reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  private samples: PlaybackWaveform | null = null;
  private url: string | null = null;
  private frame = 0;
  private run: Run | null = null;

  constructor(
    private readonly model: () => Confirmed | null,
    private readonly context: () => ConfirmationContext | null,
  ) {
    const card = mountPlaybackLayout(this.meter);
    this.meter.append(...this.bars);
    card.addEventListener("click", () => this.toggleCard());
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
      run.revocation = null;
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
        if (!run.revocation && run.device && !deviceSettled(run.device))
          void this.deviceCommand(run, "stop");
      } else if (run.device && !deviceSettled(run.device)) {
        void this.pollDevice(run);
      }
    });
    watchOfflineInvalidation((child) => this.revoke(child, child === null ? "context" : "service"));
    watchOfflineInvalidation((child) => this.revoke(child, "voice_synthesis"), "voice_synthesis");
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
      revocation: null,
      voiceEpoch: 0,
      phoneRequest: null,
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
    elements.speak.removeAttribute("data-playing");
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

  private revoke(childId: string | null, purpose: Revocation): void {
    const run = this.run;
    if (!this.live(run) || (childId !== null && !sameId(childId, run.context.childId))) return;
    if (run.revocation === "service" || run.revocation === purpose) return;
    if (purpose === "voice_synthesis") {
      if (childId === null || run.revocation) return;
      run.voiceEpoch += 1;
      const usingPersonal =
        run.binding?.preset.kind === "personal" && (run.playbackId || run.requestKey);
      if (run.preset?.kind !== "personal" && !usingPersonal) return;
    }
    const interrupted = run.revocation !== null;
    run.revocation = purpose;
    run.preset = null;
    if (!interrupted) this.stopRevokedRun(run);
    else this.paint();
  }

  private stopRevokedRun(run: Run): void {
    run.note = "";
    if (run.deviceId) {
      run.stopOnReady = true;
      if (run.device && !deviceSettled(run.device)) {
        void this.deviceCommand(run, "stop");
        return;
      }
      if (!run.device) run.stage = run.requestKey ? "device_unknown" : "unavailable";
      this.paint();
      return;
    }
    run.phoneRequest?.abort();
    run.requestKey = null;
    run.expectedStart = null;
    if (run.playbackId && !run.closing && !terminal(run.stage)) {
      this.stop("stopped");
      return;
    }
    this.release();
    if (!run.playbackId) run.stage = "unavailable";
    this.paint();
  }

  async toggle(): Promise<void> {
    const run = this.run;
    if (!this.live(run) || elements.speak.disabled) return;
    if (run.revocation) {
      if (run.device && !deviceSettled(run.device)) await this.pollDevice(run);
      else if (!run.deviceId && run.stage === "uncertain") await this.report(run);
      return;
    }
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
    const voiceEpoch = run.voiceEpoch;
    run.stage = "loading";
    run.preset = null;
    run.note = "";
    this.paint();
    try {
      const signal = run.controller.signal;
      const preset = run.useStandard
        ? await playbackStandard(run.context, signal)
        : await readPlaybackChoice(run.context.childId, signal);
      if (!this.live(run) || run.revocation) return;
      if (preset?.kind === "personal" && voiceEpoch !== run.voiceEpoch) {
        run.stage = "unavailable";
        run.note = "个人声线合成用途已变化，请重新核对。";
        this.paint();
        return;
      }
      run.preset = preset;
      run.stage = preset ? "ready" : "unavailable";
      if (run.useStandard) {
        run.note = preset ? "已选本次使用标准音色。点播报后开始播放。" : "当前没有可用的标准音色。";
      }
      this.paint();
    } catch {
      if (!this.live(run) || run.revocation) return;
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
    run.binding = null;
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
    if (!confirmed || !expressionId || !run.preset || run.revocation) return;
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
    const binding: PlaybackBinding = {
      childId: run.context.childId,
      expressionId,
      confirmedRevision: confirmed.confirmedRevision,
      preset: run.preset,
    };
    run.binding = binding;
    const phone = run.deviceId ? null : new AbortController();
    run.phoneRequest = phone;
    const signal = phone
      ? AbortSignal.any([run.controller.signal, phone.signal])
      : run.controller.signal;
    this.paint();
    try {
      const account = await playbackIdentity(run.context, signal);
      if (!this.live(run) || run.binding !== binding || signal.aborted || run.revocation) return;
      run.csrf = account.csrfToken;
      const key = (run.requestKey ??= crypto.randomUUID());
      if (run.deviceId) {
        const accepted = await requestDevice(binding, run.deviceId, key, run.csrf, signal);
        if (!this.live(run) || run.binding !== binding) return;
        run.playbackId = accepted.playbackId;
        run.requestKey = null;
        this.useDeviceReceipt(run, accepted);
        if (!deviceSettled(accepted) && (accepted.delivery === "reserved" || run.revocation)) {
          await this.deviceCommand(run, run.stopOnReady || document.hidden ? "stop" : "start");
        } else if (!deviceSettled(accepted)) {
          this.schedulePoll(run);
        }
        return;
      }
      const accepted = await requestPlayback(binding, key, run.csrf, signal);
      if (!this.live(run) || run.binding !== binding || signal.aborted) return;
      run.playbackId = accepted.playbackId;
      run.requestKey = null;
      const samples = await readPlaybackWaveform(accepted.audioUrl, signal);
      await playbackIdentity(run.context, signal);
      if (!this.live(run) || run.binding !== binding || signal.aborted || run.closing) return;
      this.samples = samples;
      this.url = URL.createObjectURL(samples.blob);
      this.audio.src = this.url;
      await this.playAudio(run, "started");
    } catch (error) {
      if (!this.live(run) || run.binding !== binding || signal.aborted) return;
      if (run.revocation) {
        run.stage = run.deviceId && run.requestKey ? "device_unknown" : "unavailable";
        this.paint();
        return;
      }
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
    } finally {
      if (run.phoneRequest === phone) run.phoneRequest = null;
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
    else if (run.revocation)
      run.stage =
        received.commandAction === "stop" && received.delivery === "awaiting_receipt"
          ? "device_pending"
          : "device_unknown";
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
    } catch (error) {
      if (!this.live(run) || generation !== run.pollGeneration) return;
      run.stage = "device_unknown";
      run.note = "";
      if (
        run.revocation &&
        error instanceof MemberInvitationError &&
        [401, 403, 404, 410].includes(error.status)
      )
        this.haltPolling(run);
      this.paint();
    } finally {
      if (generation === run.pollGeneration) this.schedulePoll(run);
    }
  }

  private async deviceCommand(run: Run, action: DeviceAction): Promise<void> {
    const device = run.device;
    const binding = run.binding;
    const csrf = run.csrf;
    if (
      !this.live(run) ||
      !device ||
      !binding ||
      !csrf ||
      deviceSettled(device) ||
      (run.revocation && action !== "stop")
    )
      return;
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
    const playbackId = run.playbackId;
    run.expectedStart = event;
    run.stage = "changing";
    this.paint();
    try {
      await this.audio.play();
    } catch {
      if (this.live(run) && !run.revocation && run.playbackId === playbackId) this.stop("failed");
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
        const stopped = run.revocation
          ? run.events.find((event) => event.type === "stopped")
          : null;
        run.events.splice(
          0,
          run.events.length,
          stopped ?? { eventId: crypto.randomUUID(), type: "failed", positionMs: run.position },
        );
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
    const display = presentation(run);
    this.status.textContent = display.status;
    this.status.hidden = !this.status.textContent;
    const device = run.device;
    const length = device ? (device.durationMs ?? 0) / 1000 : this.audio.duration;
    this.duration.hidden = !Number.isFinite(length) || length <= 0;
    if (!this.duration.hidden)
      this.duration.textContent =
        clock(device ? device.positionMs / 1000 : this.audio.currentTime) + " / " + clock(length);
    elements.speak.hidden = false;
    elements.speak.disabled = display.speakDisabled;
    elements.speakLabel.textContent = display.speak;
    const playing = display.controlsPlayback && run.stage === "playing";
    const icon = playing ? "pause" : display.controlsPlayback ? "play" : "speaker-high";
    if (!elements.speakIcon.firstElementChild?.classList.contains(`ph-${icon}`))
      elements.speakIcon.replaceChildren(expressionIcon(icon));
    elements.speak.toggleAttribute("data-playing", playing);
    this.stopButton.hidden = display.stopHidden;
    this.phone.hidden = display.phoneHidden;
    this.output.disabled = display.outputDisabled;
    this.standard.hidden = display.standardHidden;
    this.showCardControl(display.controlsPlayback, run);
    this.draw(playing && !run.deviceId);
  }
}
