import { normalizeExpression } from "../expression-confirmation/workspace.ts";
import { categories, isCategory, readRecord, RecordsError, reviseRecord } from "./api.ts";
import type { ExpressionRecord, RevisionOperation } from "./api.ts";
import { OriginalAudio, originalAudioPath } from "./audio.ts";
import { RecordDelete } from "./delete.ts";
import { element, notice, recordMetadata } from "./view.ts";

interface DetailHost {
  readonly denied: (error: unknown) => boolean;
  readonly csrf: (signal: AbortSignal) => Promise<string>;
  readonly saved: () => void;
  readonly deleted: () => void;
}

interface Target {
  readonly row: ExpressionRecord;
  readonly controller: AbortController;
  readonly opener: HTMLButtonElement;
  readonly dates: Intl.DateTimeFormat;
  readonly requesterId: string;
}

interface Recovery {
  readonly operation: RevisionOperation | null;
  current: ExpressionRecord | null;
}

export class RecordDetail {
  private readonly dialog = element<HTMLDialogElement>("record-detail");
  private readonly title = element("detail-title");
  private readonly content = element("detail-content");
  private readonly status = element("detail-status");
  private readonly closeButton = element<HTMLButtonElement>("close-detail");
  private readonly retryDetail = element<HTMLButtonElement>("retry-detail");
  private readonly editButton = element<HTMLButtonElement>("edit-record");
  private readonly deleteButton = element<HTMLButtonElement>("delete-record");
  private readonly editForm = element<HTMLFormElement>("record-edit");
  private readonly text = element<HTMLTextAreaElement>("edit-confirmed");
  private readonly category = element<HTMLSelectElement>("edit-category");
  private readonly counter = element("edit-count");
  private readonly textError = element("text-error");
  private readonly categoryError = element("category-error");
  private readonly saveButton = element<HTMLButtonElement>("save-record");
  private readonly cancelButton = element<HTMLButtonElement>("cancel-edit");
  private readonly retryWrite = element<HTMLButtonElement>("retry-write");
  private readonly reviewPanel = element("revision-panel");
  private readonly reviewNotice = element("revision-notice");
  private readonly readRevision = element<HTMLButtonElement>("read-revision");
  private readonly useRevision = element<HTMLButtonElement>("use-revision");
  private readonly audioButton = element<HTMLButtonElement>("record-audio");
  private readonly audioLabel = element("audio-label");
  private readonly audioIcon = element("audio-icon");
  private readonly audioStatus = element("audio-status");
  private readonly audio: OriginalAudio;
  private readonly deletion: RecordDelete;
  private target: Target | null = null;
  private record: ExpressionRecord | null = null;
  private editing = false;
  private recovery: Recovery | null = null;
  private busy: "read" | "review" | "write" | null = null;
  private message = "";

  constructor(private readonly host: DetailHost) {
    this.deletion = new RecordDelete({
      denied: host.denied,
      csrf: host.csrf,
      back: (record) => {
        this.record = record;
        if (!record) {
          void this.load();
          this.title.focus();
          return;
        }
        this.draw();
        this.deleteButton.focus();
      },
      leave: () => this.close(true),
      deleted: () => {
        this.close();
        host.deleted();
      },
    });
    this.audio = new OriginalAudio((phase, message) => {
      const stoppable = phase === "loading" || phase === "playing";
      this.audioLabel.textContent = stoppable
        ? "停止原音"
        : phase === "ready"
          ? "播放原音"
          : "听原音";
      this.audioIcon.className = stoppable ? "ph-bold ph-stop" : "ph-bold ph-speaker-high";
      notice(this.audioStatus, message);
    }, host.denied);
    this.audioButton.addEventListener("click", () => {
      const path = this.record && originalAudioPath(this.record);
      if (path && !this.editing && !this.deletion.active) void this.audio.toggle(path);
    });
    this.closeButton.addEventListener("click", () => this.dismiss());
    this.dialog.addEventListener("cancel", (event) => {
      event.preventDefault();
      this.dismiss();
    });
    this.editButton.addEventListener("click", () => this.beginEdit());
    this.deleteButton.addEventListener("click", () => this.beginDelete());
    this.retryDetail.addEventListener("click", () => void this.load());
    this.cancelButton.addEventListener("click", () => this.cancelEdit());
    this.text.addEventListener("input", () => {
      this.textFeedback("");
      this.updateCount();
    });
    this.category.addEventListener("change", () => this.categoryFeedback(""));
    this.editForm.addEventListener("submit", (event) => {
      event.preventDefault();
      this.submit();
    });
    this.readRevision.addEventListener("click", () => void this.review());
    this.useRevision.addEventListener("click", () => this.acceptCurrent());
    this.retryWrite.addEventListener("click", () => {
      const recovery = this.recovery;
      if (recovery?.operation && recovery.current) void this.save(recovery.operation);
    });
  }

  open(
    row: ExpressionRecord,
    opener: HTMLButtonElement,
    dates: Intl.DateTimeFormat,
    requesterId: string,
  ): void {
    this.close();
    this.target = { row, controller: new AbortController(), opener, dates, requesterId };
    this.dialog.showModal();
    this.title.focus();
    void this.load();
  }

  private dismiss(): void {
    if (this.deletion.active) this.deletion.dismiss();
    else if (this.busy !== "write") this.close(true);
  }

  close(restoreFocus = false): void {
    const target = this.target;
    target?.controller.abort();
    this.target = null;
    this.record = null;
    this.busy = null;
    this.message = "";
    this.clearEdit();
    this.deletion.clear();
    this.audio.stop();
    if (this.dialog.open) this.dialog.close();
    this.draw();
    if (restoreFocus && target?.opener.isConnected) target.opener.focus();
  }

  stopAudio(): void {
    this.audio.stop();
  }

  private async load(): Promise<void> {
    const target = this.target;
    if (!target || this.busy) return;
    this.busy = "read";
    this.message = "正在读取记录详情…";
    this.draw();
    try {
      const record = await readRecord(target.row, target.controller.signal);
      if (this.target !== target) return;
      this.record = record;
      this.message = "";
    } catch (error) {
      if (this.target !== target || this.host.denied(error)) return;
      this.message = "暂时无法读取记录详情，请重试。";
    } finally {
      this.finish(target);
    }
  }

  private finish(target: Target): void {
    if (this.target !== target) return;
    this.busy = null;
    this.draw();
  }

  private beginEdit(): void {
    const record = this.record;
    if (!record || this.busy || this.deletion.active) return;
    this.audio.stop();
    this.editing = true;
    this.text.value = record.confirmedText;
    this.category.value = record.category;
    this.updateCount();
    this.draw();
    this.text.focus();
  }

  private beginDelete(): void {
    const { record, target } = this;
    if (!record || !target || this.busy || this.editing || this.deletion.active) return;
    this.audio.stop();
    this.message = "";
    this.deletion.open(record, target);
    this.draw();
    this.title.focus();
  }

  private clearEdit(): void {
    this.editing = false;
    this.recovery = null;
    this.editForm.reset();
    this.counter.textContent = "";
    this.textFeedback("");
    this.categoryFeedback("");
  }

  private cancelEdit(): void {
    if (this.busy) return;
    const needsRefresh = this.recovery !== null;
    this.clearEdit();
    this.message = "";
    if (needsRefresh) {
      this.record = null;
      this.title.focus();
      void this.load();
      return;
    }
    this.draw();
    this.editButton.focus();
  }

  private updateCount(): void {
    const length = [...normalizeExpression(this.text.value)].length;
    this.counter.textContent = `${length} / 500 字`;
  }

  private textFeedback(message: string): void {
    this.text.setAttribute("aria-invalid", String(!!message));
    notice(this.textError, message);
  }

  private categoryFeedback(message: string): void {
    this.category.setAttribute("aria-invalid", String(!!message));
    notice(this.categoryError, message);
  }

  private submit(): void {
    const base = this.record;
    if (!base || !this.editing || this.busy || this.recovery) return;
    this.textFeedback("");
    this.categoryFeedback("");
    const confirmedText = normalizeExpression(this.text.value);
    const category = this.category.value;
    const length = [...confirmedText].length;
    if (length < 1 || length > 500) {
      this.textFeedback(length < 1 ? "请输入已确认文本。" : "已确认文本最多 500 字。");
      this.text.focus();
      return;
    }
    if (!isCategory(category)) {
      this.categoryFeedback("请选择有效的表达分类。");
      this.category.focus();
      return;
    }
    if (confirmedText === base.confirmedText && category === base.category) {
      this.message = "请先修改文本或分类。";
      this.draw();
      return;
    }
    const body = {
      expectedRevision: base.revision,
      ...(confirmedText !== base.confirmedText ? { confirmedText } : {}),
      ...(category !== base.category ? { category } : {}),
    };
    void this.save({ key: crypto.randomUUID(), body });
  }

  private async save(operation: RevisionOperation): Promise<void> {
    const { target, record } = this;
    if (!target || !record || this.busy || !this.editing) return;
    const retry = this.recovery?.operation === operation;
    this.busy = "write";
    this.message = "正在保存修订…";
    this.draw();
    try {
      const signal = target.controller.signal;
      const csrf = await this.host.csrf(signal);
      if (this.target !== target) return;
      await reviseRecord(record, operation, csrf, signal);
      if (this.target !== target) return;
      this.close();
      this.host.saved();
    } catch (error) {
      if (this.target !== target || this.host.denied(error)) return;
      this.saveError(error, operation, retry);
    } finally {
      this.finish(target);
    }
  }

  private saveError(error: unknown, operation: RevisionOperation, retry: boolean): void {
    this.message = "暂时无法保存修订，请重试。";
    if (error instanceof RecordsError && error.status === 409) {
      this.recovery = { operation: null, current: null };
      this.message = "服务器上的记录版本或提交状态已变化。";
      return;
    }
    if (retry || (error instanceof RecordsError && error.uncertain)) {
      this.recovery = { operation, current: null };
      this.message = "提交结果尚待核对。";
      return;
    }
    if (error instanceof RecordsError && error.status === 422) {
      this.message = error.message;
      if (error.fields.includes("confirmedText")) this.textFeedback("请核对已确认文本。");
      if (error.fields.includes("category")) this.categoryFeedback("请核对表达分类。");
    }
  }

  private async review(): Promise<void> {
    const { target, record, recovery } = this;
    if (!target || !record || !recovery || this.busy) return;
    recovery.current = null;
    this.busy = "review";
    this.message = "正在读取当前版本…";
    this.draw();
    try {
      const current = await readRecord(record, target.controller.signal);
      if (this.target !== target) return;
      recovery.current = current;
      this.message = "";
    } catch (error) {
      if (this.target !== target || this.host.denied(error)) return;
      this.message = "暂时无法读取当前版本，请重试。";
    } finally {
      this.finish(target);
    }
    if (this.target === target && recovery.current) element("revision-heading").focus();
  }

  private acceptCurrent(): void {
    const { record, recovery } = this;
    const current = recovery?.current;
    if (!record || !current || recovery.operation || this.busy) return;
    if (normalizeExpression(this.text.value) === record.confirmedText)
      this.text.value = current.confirmedText;
    if (this.category.value === record.category) this.category.value = current.category;
    this.record = current;
    this.recovery = null;
    this.message = `已核对版本 ${current.revision}，可以继续修改或保存。`;
    this.updateCount();
    this.draw();
    this.text.focus();
  }

  private draw(): void {
    const { record, editing, recovery, busy } = this;
    const deleting = this.deletion.active;
    this.title.textContent = deleting ? "确认删除表达记录" : editing ? "修订记录" : "记录详情";
    this.content.hidden = !record || deleting;
    this.closeButton.hidden = deleting;
    this.closeButton.disabled = busy === "write";
    if (deleting) this.dialog.setAttribute("aria-describedby", "delete-note");
    else this.dialog.removeAttribute("aria-describedby");
    this.retryDetail.hidden = !(this.target && !record && !busy);
    notice(this.status, this.message);
    element("detail-confirmed").textContent = record?.confirmedText ?? "";
    element("detail-raw").textContent = record ? (record.rawText ?? "没有识别原文") : "";
    const dates = this.target?.dates;
    element("detail-metadata").textContent =
      record && dates ? recordMetadata(record, dates).join(" · ") : "";
    element("confirmed-field").hidden = editing;
    element("record-metadata").hidden = editing;
    element("detail-actions").hidden = editing;
    const playable = record !== null && originalAudioPath(record) !== null;
    this.audioButton.hidden = !playable;
    element("audio-unavailable").hidden = playable;

    this.editForm.hidden = !editing;
    this.text.readOnly = !!busy || !!recovery?.operation;
    this.category.disabled = this.text.readOnly;
    this.cancelButton.disabled = !!busy;
    this.saveButton.hidden = !!recovery;
    this.saveButton.disabled = !!busy;
    this.retryWrite.hidden = !(recovery?.operation && recovery.current);
    this.retryWrite.disabled = !!busy;
    this.drawReview(recovery);
  }

  private drawReview(recovery: Recovery | null): void {
    this.reviewPanel.hidden = !recovery;
    const current = recovery?.current;
    this.reviewNotice.textContent = recovery?.operation
      ? "核对当前版本后，可使用原提交标识重试。"
      : "草稿已保留。请核对当前版本，未修改的字段会沿用该版本。";
    element("current-revision").hidden = !current;
    element("revision-heading").textContent = current ? `当前版本 ${current.revision}` : "";
    element("revision-text").textContent = current?.confirmedText ?? "";
    element("revision-category").textContent = current ? categories[current.category] : "";
    this.readRevision.disabled = !!this.busy;
    this.useRevision.hidden = !current || !!recovery?.operation;
    this.useRevision.disabled = !!this.busy;
  }
}
