import type { SessionMetadata } from "../../account/contracts.ts";
import { WorkspaceError } from "../../child-workspace/session.ts";
import { sameId } from "../../grants/api/primitives.ts";
import { action, el } from "../../reading/ui/dom.ts";
import { BuildPanel } from "../adaptation/build.ts";
import { checkSession, CollectionError } from "../api.ts";
import {
  checkSampleMedia,
  confirmSample,
  readCapture,
  removeSample,
  sampleMediaPath,
  type Confirmation,
  type Removal,
} from "../capture/api.ts";
import { CaptureAudio } from "../capture/audio.ts";
import type { CaptureContext, SampleView } from "../capture/contracts.ts";
import { nextItem } from "../capture/flow.ts";
import { closeDialog, controls, showDialog } from "../view.ts";
import {
  replacementDetails,
  sampleNotice,
  showConfirmationRecovery,
  showRemoval,
} from "./detail.ts";
import { SampleList, sampleVersion } from "./view.ts";

type Operation =
  | { readonly kind: "remove"; readonly request: Removal }
  | { readonly kind: "confirm"; readonly request: Confirmation };

interface PendingWrite {
  readonly operation: Operation;
  readonly receipt: number | "removed" | null;
}

export interface SampleRecovery {
  readonly collectionId: string;
  readonly sessionId: string;
  readonly pending: PendingWrite;
}

interface Options {
  readonly current: () => boolean;
  readonly changed: () => void;
  readonly updated: (data: CaptureContext, session: SessionMetadata) => void;
  readonly invalid: (error: unknown) => void;
  readonly resume: (itemId: string | null, retake: boolean) => void;
  readonly recover: (pending: SampleRecovery | null) => void;
  readonly openAdaptation: (jobId: string) => void;
}

interface Detail {
  readonly id: string;
  step: "inspect" | "replace" | "remove";
  reason: string;
}

function statusOf(error: unknown): number {
  return error instanceof CollectionError || error instanceof WorkspaceError ? error.status : 0;
}

function denied(error: unknown, reading = false): boolean {
  const status = statusOf(error);
  return [401, 403, 410].includes(status) || (reading && [404, 409].includes(status));
}

function messageOf(error: unknown): string {
  return error instanceof CollectionError || error instanceof WorkspaceError
    ? error.message
    : "采集服务暂不可用，请检查网络后重试。";
}

function sameSample(left: SampleView | undefined, right: SampleView | undefined): boolean {
  return !left || !right
    ? left === right
    : sameId(left.sampleId, right.sampleId) &&
        left.revision === right.revision &&
        left.confirmed === right.confirmed;
}

function target(operation: Operation): string {
  return operation.kind === "remove"
    ? operation.request.sampleId
    : operation.request.sample.sampleId;
}

export class SampleReview {
  private readonly events = new AbortController();
  private readonly list: SampleList;
  private readonly audio: CaptureAudio;
  private readonly adaptation: BuildPanel;
  private readonly timer: number;
  private detail: Detail | null = null;
  private preview: HTMLButtonElement | null = null;
  private audioFeedback: HTMLElement | null = null;
  private pending: PendingWrite | null;
  private busy = false;
  private checking = false;
  private needsRead = false;
  private generation = 0;
  private message = "";
  private detailMessage = "";

  constructor(
    private data: CaptureContext,
    private readonly sessionId: string,
    private readonly options: Options,
    recovery: SampleRecovery | null,
  ) {
    this.pending = recovery?.pending ?? null;
    this.list = new SampleList(controls.samples);
    this.audio = new CaptureAudio(
      () => this.renderAudio(),
      () => void this.verifyAccess(this.selected()),
    );
    this.list.show(data, (sample) => this.inspect(sample));
    if (this.pending) this.list.feedback(this.recoveryMessage(this.pending));
    this.adaptation = new BuildPanel(data.collection, sessionId, {
      current: () => this.current(),
      locked: () => this.busy || !!this.pending || this.needsRead,
      changed: options.changed,
      invalid: options.invalid,
      open: options.openAdaptation,
    });
    controls.samples.append(this.adaptation.element);
    void this.adaptation.refresh();
    controls.dialog.addEventListener("close", () => this.dialogClosed(), this.events);
    controls.dialog.addEventListener(
      "cancel",
      (event) => {
        if (this.busy) event.preventDefault();
        else this.audio.stop();
      },
      this.events,
    );
    window.addEventListener(
      "offline",
      () => {
        this.audio.stop();
        this.renderAudio("网络连接已中断，已停止试听。");
      },
      this.events,
    );
    this.timer = window.setInterval(() => void this.verifyAccess(), 4_000);
  }

  get primaryLabel(): string {
    if (this.pending) return "核对本次操作";
    if (this.needsRead) return "重新读取样本";
    return this.data.recordingAvailable && nextItem(this.data) ? "继续采集" : "";
  }

  get working(): boolean {
    return this.busy || this.adaptation.working;
  }

  primaryAction(): void {
    if (!this.current() || this.working) return;
    if (this.pending) this.openRecovery();
    else if (this.needsRead) void this.refreshConflict();
    else if (this.data.recordingAvailable && nextItem(this.data)) this.options.resume(null, false);
  }

  dispose(): void {
    this.events.abort();
    window.clearInterval(this.timer);
    this.audio.stop();
    this.adaptation.dispose();
    controls.samples.replaceChildren();
  }

  private current(): boolean {
    return !this.events.signal.aborted && this.options.current();
  }

  private selected(): SampleView | undefined {
    const id = this.detail?.id;
    return id
      ? this.data.samples.find(
          (sample) => sample.status === "accepted" && sameId(sample.sampleId, id),
        )
      : undefined;
  }

  private previous(sample: SampleView | undefined): SampleView | undefined {
    return sample && !sample.confirmed
      ? this.data.samples.find((prior) => prior.confirmed && sameId(prior.itemId, sample.itemId))
      : undefined;
  }

  private describe(sample: SampleView | undefined): HTMLElement[] {
    if (!sample) return [el("p", "当前可查看列表中没有这条样本。")];
    const item = this.data.plan.items.find((entry) => sameId(entry.itemId, sample.itemId));
    return [el("p", item?.text), el("p", sampleVersion(sample))];
  }

  private inspect(sample: SampleView): void {
    if (!this.current() || this.working) return;
    if (this.pending) {
      this.openRecovery();
      return;
    }
    if (this.needsRead) return;
    this.detail = { id: sample.sampleId, step: "inspect", reason: "" };
    this.detailMessage = "";
    this.renderDialog();
  }

  private dialogClosed(): void {
    if (controls.dialog.open || !this.detail) return;
    const id = this.detail.id;
    this.detail = null;
    this.detailMessage = "";
    this.audio.stop();
    this.preview = this.audioFeedback = null;
    this.list.focus(id);
  }

  private closeDetail(): void {
    this.audio.stop();
    closeDialog();
  }

  private renderAudio(message = this.audio.message): void {
    if (!this.preview || !this.audioFeedback) return;
    const active = this.audio.active !== null;
    const playing = active && !this.audio.paused;
    this.preview.textContent = playing ? "暂停试听" : active ? "继续试听" : "试听";
    this.preview.setAttribute("aria-pressed", String(playing));
    this.audioFeedback.textContent = message;
  }

  private changeStep(step: Detail["step"]): void {
    if (!this.detail || this.busy) return;
    this.audio.stop();
    this.detail.step = step;
    this.detailMessage = "";
    this.renderDialog();
  }

  private renderDialog(): void {
    const detail = this.detail;
    if (!detail) return;
    this.preview = this.audioFeedback = null;
    const sample = this.selected();
    const description = this.describe(sample);
    const pending = this.pending;
    const close = action("返回样本列表", () => this.closeDetail(), "secondary");
    if (detail.step === "remove") {
      showRemoval({
        description,
        message: this.detailMessage,
        reason: detail.reason,
        label: pending ? this.retryLabel(pending) : this.needsRead ? "重新读取样本" : "确认移除",
        busy: this.busy,
        readOnly: !!pending || this.needsRead,
        canSubmit: !!(sample || pending || this.needsRead),
        onInput: (value) => (detail.reason = value),
        submit: (reason) => this.submitRemoval(sample, reason),
        back: () => (sample && !pending ? this.changeStep("inspect") : this.closeDetail()),
      });
      return;
    }
    if (pending || this.busy || this.needsRead) {
      showConfirmationRecovery(
        this.detailMessage,
        pending ? this.retryLabel(pending) : "重新读取样本",
        this.busy,
        () => {
          if (pending) void this.write(pending);
          else void this.refreshConflict();
        },
      );
      return;
    }
    const previous = this.previous(sample);
    if (sample && previous && detail.step === "replace") {
      showDialog(
        "替换已确认样本？",
        [...description.slice(0, 1), ...replacementDetails(previous, sample)],
        [
          action("返回试听", () => this.changeStep("inspect"), "secondary"),
          action("确认替换", () => this.submitConfirmation(sample, previous), "primary"),
        ],
      );
      return;
    }
    const notice = sampleNotice(this.detailMessage);
    if (!sample) {
      showDialog("试听样本", [...description, notice], [close]);
      return;
    }
    const path = sampleMediaPath(sample);
    this.preview = action(
      "试听",
      () => this.audio.toggle(path, "这段原音", "pause"),
      "capture-outline",
    );
    this.audioFeedback = sampleNotice();
    const redo = action("重录本题", () => this.retake(sample), "secondary");
    redo.disabled = !this.data.recordingAvailable;
    const remove = action("移除样本", () => this.changeStep("remove"), "danger");
    const buttons = [redo, remove, close];
    if (!sample.confirmed) {
      buttons.unshift(
        action(
          "确认这条",
          () => {
            if (previous) this.changeStep("replace");
            else this.submitConfirmation(sample, undefined);
          },
          "primary",
        ),
      );
    }
    if (!this.data.recordingAvailable)
      description.push(el("p", this.data.unavailableReason ?? "当前录音条件不可用。"));
    else if (sample.confirmed || previous)
      description.push(el("p", "重录时会保留本题已确认的样本，直到你确认新录音。"));
    showDialog("试听样本", [...description, this.preview, this.audioFeedback, notice], buttons);
    this.renderAudio();
  }

  private retake(sample: SampleView): void {
    if (!this.current() || this.busy || !sameSample(sample, this.selected())) return;
    this.audio.stop();
    this.options.resume(sample.itemId, true);
  }

  private submitConfirmation(sample: SampleView, previous: SampleView | undefined): void {
    if (!sameSample(sample, this.selected()) || !sameSample(previous, this.previous(sample)))
      return;
    const request = { key: crypto.randomUUID(), sample, previous };
    void this.write({ operation: { kind: "confirm", request }, receipt: null });
  }

  private submitRemoval(sample: SampleView | undefined, reason: string): void {
    if (this.pending) {
      void this.write(this.pending);
      return;
    }
    if (this.needsRead) {
      void this.refreshConflict();
      return;
    }
    if (!sample || !sameSample(sample, this.selected())) return;
    const request = {
      key: crypto.randomUUID(),
      sampleId: sample.sampleId,
      expectedRevision: sample.revision,
      reason,
    };
    void this.write({ operation: { kind: "remove", request }, receipt: null });
  }

  private setPending(pending: PendingWrite | null): void {
    this.pending = pending;
    this.options.recover(
      pending
        ? {
            collectionId: this.data.collection.collectionId,
            sessionId: this.sessionId,
            pending,
          }
        : null,
    );
  }

  private openRecovery(): void {
    const pending = this.pending;
    if (!pending) return;
    const { operation } = pending;
    this.detail = {
      id: target(operation),
      step: operation.kind === "remove" ? "remove" : "inspect",
      reason: operation.kind === "remove" ? operation.request.reason : "",
    };
    this.detailMessage = this.recoveryMessage(pending);
    this.renderDialog();
  }

  private retryLabel({ operation, receipt }: PendingWrite): string {
    if (receipt !== null) return "重新读取样本";
    return operation.kind === "remove" ? "重试本次移除" : "重试本次确认";
  }

  private recoveryMessage({ operation, receipt }: PendingWrite): string {
    if (receipt !== null) return "操作已收到回执，样本和数量暂未核对，请重新读取。";
    const action = operation.kind === "remove" ? "移除" : "确认";
    return `本次${action}结果暂无法核对，可以重试同一次操作。`;
  }

  private readSession(signal = this.events.signal): Promise<SessionMetadata> {
    return checkSession(this.data.collection.childId, signal, this.sessionId);
  }

  private async read(signal = this.events.signal) {
    const data = await readCapture(this.data.collection, signal);
    return { data, session: await this.readSession(signal) };
  }

  private adopt(data: CaptureContext, session: SessionMetadata): void {
    const selectedBefore = this.selected();
    const previousBefore = this.previous(selectedBefore);
    const before = this.data;
    this.data = data;
    this.options.updated(data, session);
    void this.adaptation.refresh(data.collection);
    if (
      before.recordingAvailable !== data.recordingAvailable ||
      before.unavailableReason !== data.unavailableReason ||
      before.collection.confirmedItemIds.length !== data.collection.confirmedItemIds.length ||
      before.samples.length !== data.samples.length ||
      before.samples.some((sample, index) => !sameSample(sample, data.samples[index]))
    ) {
      this.list.show(data, (sample) => this.inspect(sample));
      this.options.changed();
    }
    const selected = this.selected();
    if (
      !this.busy &&
      !this.pending &&
      this.detail &&
      controls.dialog.open &&
      (!sameSample(selectedBefore, selected) ||
        !sameSample(previousBefore, this.previous(selected)))
    ) {
      this.audio.stop();
      if (this.detail.step === "replace") this.detail.step = "inspect";
      this.detailMessage = "样本已变化，请重新核对。";
      this.renderDialog();
    }
  }

  async verifyAccess(media?: SampleView): Promise<void> {
    if (!this.current() || this.checking || this.busy) return;
    this.checking = true;
    const unchanged = this.generation;
    const current = () => this.current() && this.generation === unchanged;
    const signal = AbortSignal.any([this.events.signal, AbortSignal.timeout(4_000)]);
    try {
      const fresh = await this.read(signal);
      if (!current()) return;
      this.adopt(fresh.data, fresh.session);
      const sample = media ?? (this.audio.active ? this.selected() : undefined);
      if (sample && sameSample(sample, this.selected())) {
        try {
          await checkSampleMedia(sample, signal);
        } catch (error) {
          if (!current() || !sameSample(sample, this.selected())) return;
          if (statusOf(error) === 401) this.options.invalid(error);
          else {
            this.audio.stop();
            this.renderAudio(
              denied(error, true) ? "这段原音当前无法访问。" : "读取原音失败，请重试。",
            );
          }
        }
      }
    } catch (error) {
      if (current()) {
        if (denied(error, true)) this.options.invalid(error);
        else {
          this.adaptation.unverified();
          if (this.audio.active) {
            this.audio.stop();
            this.renderAudio("暂未核对原音访问权限，已停止试听。");
          }
        }
      }
    } finally {
      this.checking = false;
    }
  }

  private async refreshConflict(manageBusy = true): Promise<void> {
    if (!this.current() || (manageBusy && this.busy)) return;
    this.needsRead = this.busy = true;
    this.generation += 1;
    if (manageBusy) this.feedback("正在重新核对样本版本…");
    try {
      const fresh = await this.read();
      if (!this.current()) return;
      this.adopt(fresh.data, fresh.session);
      this.needsRead = false;
      const sample = this.selected();
      this.detailMessage = sample
        ? `已读取样本版本 ${sample.revision}，请重新核对后操作。`
        : "这条样本当前不在可查看列表中。";
      this.message = "样本列表已重新读取。";
    } catch (error) {
      if (!this.current()) return;
      if (denied(error, true)) this.options.invalid(error);
      else this.detailMessage = this.message = "暂未读到最新样本。请重新读取后再操作。";
    } finally {
      if (manageBusy && this.current()) this.finishWork();
    }
  }

  private async write(pending: PendingWrite): Promise<void> {
    if (!this.current() || this.busy) return;
    this.busy = true;
    this.generation += 1;
    this.audio.stop();
    const { operation } = pending;
    const retry = this.pending === pending;
    let receipt = pending.receipt;
    let writing = false;
    this.feedback(receipt === null ? "正在提交样本操作…" : "正在读取当前样本…");
    try {
      if (receipt === null) {
        const session = await this.readSession();
        if (!this.current()) return;
        this.setPending(pending);
        writing = true;
        if (operation.kind === "remove") {
          await removeSample(operation.request, session.csrfToken, this.events.signal);
          receipt = "removed";
        } else {
          const reply = await confirmSample(
            operation.request,
            session.csrfToken,
            this.events.signal,
          );
          receipt = reply.collectionRevision;
        }
        if (!this.current()) return;
        this.setPending({ operation, receipt });
      }
      const fresh = await this.read();
      if (!this.current()) return;
      if (
        (receipt === "removed" &&
          fresh.data.samples.some((sample) => sameId(sample.sampleId, target(operation)))) ||
        (typeof receipt === "number" && fresh.data.collection.revision < receipt)
      )
        throw new CollectionError("暂未读到操作后的样本版本。");
      this.adopt(fresh.data, fresh.session);
      this.setPending(null);
      const confirmed = fresh.data.samples.some(
        (sample) => sample.confirmed && sameId(sample.sampleId, target(operation)),
      );
      if (operation.kind === "remove") this.message = "样本已移除。";
      else this.message = confirmed ? "样本已确认。" : "确认已收到回执，当前样本状态已变化。";
      this.closeDetail();
    } catch (error) {
      if (!this.current()) return;
      if (denied(error, receipt !== null)) this.options.invalid(error);
      else if (writing && receipt === null && [404, 409].includes(statusOf(error))) {
        this.setPending(null);
        if (this.detail?.step === "replace") this.detail.step = "inspect";
        await this.refreshConflict(false);
      } else {
        const unknown = error instanceof CollectionError && error.outcomeUnknown;
        if (receipt === null && !unknown && (!retry || statusOf(error) === 422))
          this.setPending(null);
        if (this.detail?.step === "replace") this.detail.step = "inspect";
        this.detailMessage = this.message = this.pending
          ? this.recoveryMessage(this.pending)
          : messageOf(error);
      }
    } finally {
      if (this.current()) this.finishWork();
    }
  }

  private feedback(message: string): void {
    this.detailMessage = this.message = message;
    this.finishRendering();
  }

  private finishWork(): void {
    this.busy = false;
    this.finishRendering();
  }

  private finishRendering(): void {
    this.list.feedback(this.message);
    if (controls.dialog.open) this.renderDialog();
    this.adaptation.render();
    this.options.changed();
  }
}
