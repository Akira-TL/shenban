import { action, el, link } from "../../reading/ui/dom.ts";
import { checkSession } from "../api.ts";
import type { CollectionView } from "../contracts.ts";
import { adaptationUrl } from "../routes.ts";
import { closeDialog, controls, showDialog } from "../view.ts";
import { accessLost, adaptationStatus, readBuild, submitBuild } from "./api.ts";
import type { BuildPreview, Operation } from "./contracts.ts";
import { AdaptationRecovery, outcomeUnknown } from "./recovery.ts";
import "./styles.css";

interface Options {
  readonly current: () => boolean;
  readonly locked: () => boolean;
  readonly changed: () => void;
  readonly invalid: (error: unknown) => void;
  readonly open: (jobId: string) => void;
}

function counts(preview: BuildPreview): HTMLElement[] {
  const counts = [
    ["训练样本", preview.trainingSamples, preview.minimumTrainingSamples, "至少"],
    ["验证样本", preview.validationSamples, preview.requiredValidationSamples, "需"],
    ["复测样本", preview.testSamples, preview.requiredTestSamples, "需"],
  ] as const;
  return counts.flatMap(([label, value, threshold, requirement]) => {
    if (value === null && threshold === null) return [];
    const actual = value === null ? "数量未提供" : `已确认 ${value} 条`;
    const minimum = threshold === null ? "" : `，${requirement} ${threshold} 条`;
    return [el("li", `${label}${actual}${minimum}`)];
  });
}

function previewMessage(preview: BuildPreview, draft: CollectionView): string {
  if (!preview.available) {
    return (
      preview.reason?.trim() ||
      (preview.errorCode
        ? `当前无法提交适配任务（${preview.errorCode}）。`
        : "当前无法提交适配任务。")
    );
  }
  if (preview.collectionRevision !== draft.revision)
    return "样本版本已变化，正在核对样本和适配条件。";
  return "当前样本已达到适配条件。";
}

export class BuildPanel {
  readonly element = el("section", undefined, "surface adaptation-build");
  private readonly events = new AbortController();
  private readonly recovery: AdaptationRecovery<"build">;
  private readonly status = el("p", "正在核对适配条件…");
  private readonly feedback = el("p", undefined, "adaptation-feedback");
  private readonly counts = el("ul", undefined, "adaptation-counts");
  private readonly build = action("生成语音档案", () => this.confirm(), "secondary");
  private readonly reread = action("重新读取适配条件", () => void this.refresh(), "secondary");
  private readonly retry = action("重试本次提交", () => this.retryPending(), "secondary");
  private readonly latest = link("查看适配任务", "", "secondary");
  private reading: AbortController | null = null;
  private preview: BuildPreview | null = null;
  private revision = 0;
  private readMessage = "";
  private operationMessage = "";
  private writing = false;

  constructor(
    private draft: CollectionView,
    private readonly sessionId: string,
    private readonly options: Options,
  ) {
    this.recovery = new AdaptationRecovery(
      sessionId,
      draft.childId,
      `build:${draft.collectionId}:${draft.consentId}`,
      ["build"],
    );
    this.status.setAttribute("role", "status");
    this.feedback.setAttribute("role", "status");
    this.build.setAttribute("aria-haspopup", "dialog");
    const actions = el("div", undefined, "dialog-actions");
    actions.append(this.build, this.latest, this.reread, this.retry);
    this.element.append(el("h3", "语音档案适配"), this.status, this.counts, this.feedback, actions);
    this.latest.addEventListener("click", (event) => {
      const latest = this.preview?.latestJob;
      if (!latest || !this.current() || this.writing || !navigator.onLine) {
        event.preventDefault();
        return;
      }
      if (
        event.button === 0 &&
        !event.metaKey &&
        !event.ctrlKey &&
        !event.shiftKey &&
        !event.altKey
      ) {
        event.preventDefault();
        this.options.open(latest.jobId);
      }
    });
    const { signal } = this.events;
    window.addEventListener("offline", () => this.unverified(), { signal });
    window.addEventListener("online", () => void this.refresh(), { signal });
    this.render();
  }

  get working(): boolean {
    return this.writing;
  }

  dispose(): void {
    this.events.abort();
    this.reading?.abort();
    this.element.remove();
  }

  private current(): boolean {
    return !this.events.signal.aborted && this.options.current();
  }

  unverified(): void {
    this.reading?.abort();
    this.reading = null;
    this.preview = null;
    this.readMessage = navigator.onLine ? "暂未核对当前适配条件。" : "联网后可核对适配条件。";
    this.render();
  }

  async refresh(draft = this.draft): Promise<void> {
    if (!this.current() || draft.revision < this.draft.revision) return;
    if (draft.revision !== this.draft.revision) {
      this.draft = draft;
      if (this.preview && this.preview.collectionRevision < draft.revision) this.preview = null;
      this.render();
    }
    if (this.writing || this.reading) return;
    if (!navigator.onLine) {
      this.unverified();
      return;
    }
    const request = new AbortController();
    this.reading = request;
    this.render();
    const current = () => this.current() && request === this.reading;
    try {
      const preview = await readBuild(draft, request.signal);
      await checkSession(draft.childId, request.signal, this.sessionId);
      if (!current()) return;
      if (preview.collectionRevision < Math.max(this.revision, this.draft.revision)) {
        this.preview = null;
        this.readMessage = "适配条件的版本已过时，请重新读取。";
        return;
      }
      this.preview = preview;
      this.revision = preview.collectionRevision;
      this.readMessage = "";
    } catch (error) {
      if (!current()) return;
      if (accessLost(error)) this.options.invalid(error);
      else {
        this.preview = null;
        this.readMessage = "暂时无法核对适配条件，请重新读取。";
      }
    } finally {
      if (current()) {
        this.reading = null;
        this.render();
      }
    }
  }

  private get ready(): boolean {
    return (
      this.preview?.available === true && this.preview.collectionRevision === this.draft.revision
    );
  }

  private confirm(): void {
    const preview = this.preview;
    if (!preview || !this.ready || this.writing || this.options.locked() || controls.dialog.open)
      return;
    const list = el("ul", undefined, "adaptation-counts");
    list.append(...counts(preview));
    showDialog(
      "生成语音档案？",
      [el("p", "将使用这份采集记录中已确认的样本进行个人识别适配。"), list],
      [
        action("返回样本列表", closeDialog, "secondary"),
        action(
          "确认提交",
          () => {
            closeDialog();
            if (!this.ready || preview.collectionRevision !== this.preview?.collectionRevision) {
              this.operationMessage = "适配条件已更新，请重新核对后确认。";
              this.render();
              return;
            }
            void this.write(
              {
                kind: "build",
                key: crypto.randomUUID(),
                expectedRevision: preview.collectionRevision,
              },
              false,
            );
          },
          "primary",
        ),
      ],
    );
  }

  private retryPending(): void {
    const pending = this.recovery.pending;
    if (pending && this.preview) void this.write(pending, true);
  }

  private async write(operation: Operation<"build">, recovering: boolean): Promise<void> {
    if (!this.current() || this.writing || this.options.locked() || !navigator.onLine) return;
    if (!recovering && (this.recovery.pending || !this.ready)) return;
    const scope = this.draft;
    const { signal } = this.events;
    this.reading?.abort();
    this.reading = null;
    this.writing = true;
    this.operationMessage = "正在提交适配任务…";
    this.render();
    this.options.changed();
    let received = false;
    try {
      const session = await checkSession(scope.childId, signal, this.sessionId);
      if (!this.current()) return;
      if (!recovering && (!this.ready || this.draft.revision !== operation.expectedRevision)) {
        this.operationMessage = "样本已更新，请重新核对后确认。";
        return;
      }
      this.recovery.pending = operation;
      const receipt = await submitBuild(scope, operation, session.csrfToken, signal);
      received = true;
      await checkSession(scope.childId, signal, this.sessionId);
      if (!this.current()) return;
      this.recovery.pending = null;
      this.options.open(receipt.jobId);
    } catch (error) {
      if (!this.current()) return;
      if (accessLost(error)) {
        this.options.invalid(error);
        return;
      }
      const status = adaptationStatus(error);
      const unknown = outcomeUnknown(error, recovering, received);
      this.recovery.pending = unknown ? operation : null;
      this.preview = null;
      this.operationMessage = unknown
        ? "提交结果暂未确认。重新核对条件后，可以重试同一次提交。"
        : status === 409 || status === 422
          ? "适配条件或样本版本已变化。请核对后重新提交。"
          : "适配任务暂未提交，请重新核对后再试。";
    } finally {
      if (this.current()) {
        this.writing = false;
        this.render();
        this.options.changed();
        void this.refresh();
      }
    }
  }

  render(): void {
    const blocked = this.writing || this.options.locked() || !navigator.onLine;
    const preview = this.preview;
    const pending = this.recovery.pending;
    const state = preview
      ? previewMessage(preview, this.draft)
      : this.reading
        ? "正在核对适配条件…"
        : this.readMessage || "正在核对适配条件…";
    if (this.status.textContent !== state) this.status.textContent = state;
    const latest = preview?.latestJob;
    this.latest.hidden = !latest;
    if (latest) this.latest.href = adaptationUrl(latest.collectionId, latest.jobId).href;
    else this.latest.removeAttribute("href");
    this.latest.setAttribute("aria-disabled", String(this.writing || !navigator.onLine));
    this.counts.replaceChildren(...(preview ? counts(preview) : []));
    this.counts.hidden = !this.counts.childElementCount;
    this.build.hidden = !this.ready || !!pending;
    this.build.disabled = blocked;
    this.reread.hidden = !!preview || !this.readMessage;
    this.reread.disabled = this.writing || !!this.reading || !navigator.onLine;
    this.retry.hidden = !pending || this.writing;
    this.retry.disabled = blocked || !preview;
    const message = this.operationMessage || (pending ? "上次提交结果暂未确认。" : "");
    if (this.feedback.textContent !== message) this.feedback.textContent = message;
  }
}
