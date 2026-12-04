import { selectRecordingDevice } from "./device-source.ts";
import { RecordingFlow } from "./flow.ts";
import { RecordingHold } from "./hold.ts";
import { RecordingView } from "./view.ts";
import "./style.css";

export interface ChildRecordingOptions {
  readonly currentChildId: () => string | null;
  readonly currentScene?: () => { readonly sceneId: string; readonly name: string } | undefined;
  readonly beforeOpen?: () => void;
  readonly onText: () => void;
  readonly onPhrases: () => void;
  readonly onReturn?: () => void;
  readonly onReady?: (result: {
    childId: string;
    sceneId: string | null;
    recordingId: string;
  }) => void;
}

interface DeviceMode {
  readonly lifetime: AbortController;
  readonly access: AbortController;
}

export class ChildRecordingDialog {
  private readonly view = new RecordingView();
  private readonly flow: RecordingFlow;
  private readonly lifetime = new AbortController();
  private readonly bindings = new Map<HTMLElement, () => void>();
  private opener: HTMLElement | null = null;
  private sceneId: string | null = null;
  private readonly hold = new RecordingHold();
  private deviceMode: DeviceMode | null = null;
  private confirming = false;
  private opening: Promise<void> = Promise.resolve();

  constructor(private readonly options: ChildRecordingOptions) {
    const view = this.view;
    this.flow = new RecordingFlow(options.currentChildId, () => {
      if (this.flow.phase === "closed") this.hide();
      else {
        view.render(this.flow, this.hold.sliding);
        if (this.flow.phase === "succeeded" && options.onReady) {
          const job = this.flow.job;
          queueMicrotask(() => {
            if (this.flow.job === job) this.deliver();
          });
        }
      }
    });
    const events = this.lifetime;
    view.back.addEventListener("click", () => this.requestClose(), events);
    view.dialog.addEventListener(
      "cancel",
      (event) => {
        event.preventDefault();
        this.requestClose();
      },
      events,
    );
    view.dialog.addEventListener(
      "close",
      () => {
        if (!view.dialog.open && this.flow.active) this.suspend();
      },
      events,
    );
    view.hold.addEventListener("pointerdown", (event) => this.press(event), events);
    view.hold.addEventListener(
      "click",
      (event) => {
        if (event.detail === 0) this.action(true);
      },
      events,
    );
    view.hold.addEventListener("lostpointercapture", (event) => this.release(event, true), events);
    view.action.addEventListener("click", () => this.action(false), events);
    view.cancel.addEventListener("click", () => void this.flow.cancel(), events);
    view.device.addEventListener("click", () => this.openDevice(), events);
    view.text.addEventListener(
      "click",
      () => {
        if (this.requestClose()) options.onText();
      },
      events,
    );
    view.phrases.addEventListener(
      "click",
      () => {
        if (this.requestClose()) options.onPhrases();
      },
      events,
    );
    window.addEventListener(
      "pointermove",
      (event) => {
        if (this.hold.move(event)) view.render(this.flow, this.hold.sliding);
      },
      events,
    );
    window.addEventListener("pointerup", (event) => this.release(event, false), events);
    window.addEventListener("pointercancel", (event) => this.release(event, true), events);
    for (const name of ["pagehide", "popstate", "offline"])
      window.addEventListener(name, () => this.suspend(), events);
    window.addEventListener(
      "blur",
      () => {
        if (!this.confirming && (this.hold.active || this.flow.phase === "recording")) {
          this.hold.clear();
          this.flow.interrupt("录音被打断，请准备好后重新开始。");
        }
      },
      events,
    );
    document.addEventListener(
      "visibilitychange",
      () => {
        if (document.hidden) this.suspend();
      },
      events,
    );
    window.addEventListener(
      "beforeunload",
      (event) => {
        if (this.flow.needsConfirmation || this.deviceMode) {
          event.preventDefault();
          event.returnValue = "";
        }
      },
      events,
    );
  }

  get active(): boolean {
    return this.flow.active;
  }

  bind(button: HTMLButtonElement): () => void {
    this.bindings.get(button)?.();
    const events = new AbortController();
    button.classList.add("c02-trigger");
    button.addEventListener(
      "pointerdown",
      (event) => {
        if (this.options.currentChildId() && !button.disabled) this.press(event, button);
      },
      events,
    );
    button.addEventListener(
      "click",
      (event) => {
        if (
          !button.disabled &&
          this.options.currentChildId() &&
          (event.detail === 0 || !this.active)
        )
          void this.open(button);
      },
      events,
    );
    const unbind = () => {
      events.abort();
      button.classList.remove("c02-trigger");
      this.bindings.delete(button);
    };
    this.bindings.set(button, unbind);
    return unbind;
  }

  open(opener?: HTMLElement): Promise<void> {
    if (this.lifetime.signal.aborted || document.hidden) return Promise.resolve();
    if (this.view.dialog.open) return this.opening;
    this.options.beforeOpen?.();
    const scene = this.options.currentScene?.();
    this.sceneId = scene?.sceneId ?? null;
    this.view.setScene(scene?.name ?? "");
    this.opening = this.flow.open();
    this.opener =
      opener ?? (document.activeElement instanceof HTMLElement ? document.activeElement : null);
    document.body.append(this.view.dialog);
    this.view.dialog.showModal();
    this.view.focus();
    return this.opening;
  }

  private press(event: PointerEvent, opener?: HTMLButtonElement): void {
    if (
      this.deviceMode ||
      !event.isPrimary ||
      event.button !== 0 ||
      this.hold.active ||
      (!opener && !["ready", "interrupted", "cancelled", "failed"].includes(this.flow.phase))
    )
      return;
    event.preventDefault();
    const loaded = opener ? this.open(opener) : Promise.resolve();
    this.flow.prepare();
    this.hold.begin(event, loaded, () => {
      if (this.view.dialog.open) void this.flow.start();
    });
    try {
      this.view.hold.setPointerCapture(event.pointerId);
    } catch {}
  }

  private release(event: PointerEvent, cancelled: boolean): void {
    const action = this.hold.release(event, cancelled);
    if (!action) return;
    if (action === "discard") this.flow.interrupt();
    else void this.flow.finish();
    if (this.view.hold.hasPointerCapture(event.pointerId))
      this.view.hold.releasePointerCapture(event.pointerId);
  }

  private action(mic: boolean): void {
    if (this.deviceMode) return;
    const flow = this.flow;
    if (["ready", "failed", "interrupted", "cancelled"].includes(flow.phase)) void flow.start();
    else if (flow.phase === "recording") {
      this.hold.clear();
      void flow.finish();
    } else if (mic) return;
    else if (flow.phase === "review" || flow.phase === "upload-error") void flow.submit();
    else if (flow.phase === "job-error") void flow.queryJob();
    else if (flow.phase === "cancel-error") void flow.cancel();
    else if (flow.phase === "unavailable") this.opening = flow.open();
    else if (flow.phase === "succeeded") this.deliver();
  }

  private openDevice(): void {
    const childId = this.options.currentChildId();
    if (!childId || this.hold.active || this.flow.needsConfirmation || this.deviceMode) return;
    const mode = { lifetime: new AbortController(), access: new AbortController() };
    this.deviceMode = mode;
    this.view.setDeviceMode(true);
    void selectRecordingDevice(this.view.devicePanel, childId, mode.lifetime.signal, {
      recordingAccess: mode.access.signal,
      onAccessLost: (message) => {
        if (this.deviceMode === mode) this.invalidateAccess(message);
      },
      beforeStart: () => {
        if (
          mode.access.signal.aborted ||
          this.options.currentChildId() !== childId ||
          !this.view.dialog.open
        )
          throw new Error("当前儿童工作区已变化。");
        this.options.beforeOpen?.();
      },
      onRecordingReady: (recordingId) => {
        if (
          mode.lifetime.signal.aborted ||
          mode.access.signal.aborted ||
          this.options.currentChildId() !== childId
        )
          return;
        const result = { childId, sceneId: this.sceneId, recordingId };
        const opener = this.opener;
        this.suspend();
        if (opener?.isConnected && !opener.matches(":disabled"))
          opener.focus({ preventScroll: true });
        this.options.onReady?.(result);
      },
    });
  }

  private deliver(): void {
    const job = this.flow.job;
    if (this.flow.phase !== "succeeded" || !job?.resultRef || !this.view.dialog.open) return;
    if (this.options.currentChildId() !== job.childId) {
      this.suspend();
      return;
    }
    const result = { childId: job.childId, sceneId: this.sceneId, recordingId: job.resultRef };
    if (this.requestClose()) this.options.onReady?.(result);
  }

  requestClose(): boolean {
    if (this.flow.needsConfirmation || this.deviceMode) {
      this.confirming = true;
      try {
        const prompt = this.deviceMode
          ? "要返回吗？声伴会尝试停止外设采音并丢弃尚未提交的片段。"
          : this.flow.hasReservation
            ? "要离开录音页吗？已受理的处理任务仍以服务端状态为准。"
            : "要丢弃本页录音并返回吗？";
        if (!window.confirm(prompt)) return false;
      } finally {
        this.confirming = false;
      }
    }
    const opener = this.opener;
    const cancelled = this.flow.phase !== "succeeded";
    this.suspend();
    if (opener?.isConnected && !opener.matches(":disabled")) opener.focus({ preventScroll: true });
    if (cancelled) this.options.onReturn?.();
    return true;
  }

  private hide(): void {
    this.hold.clear();
    this.deviceMode?.lifetime.abort();
    this.deviceMode = null;
    this.view.setDeviceMode(false);
    if (this.view.dialog.open) this.view.dialog.close();
    this.view.dialog.remove();
    this.opener = null;
    this.sceneId = null;
  }

  suspend(): void {
    this.flow.suspend();
  }

  invalidateAccess(message: string): void {
    const mode = this.deviceMode;
    if (!mode) {
      this.suspend();
      return;
    }
    if (mode.access.signal.aborted) return;
    this.hold.clear();
    mode.access.abort();
    this.flow.unavailable(message);
  }

  dispose(): void {
    this.lifetime.abort();
    for (const unbind of this.bindings.values()) unbind();
    this.suspend();
  }
}
