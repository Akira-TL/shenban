import { noLaterThan } from "../../member-invitations/primitives.ts";
import { action, el } from "../../reading/ui/dom.ts";
import { checkSession, CollectionError } from "../api.ts";
import { collectionProfileUrl } from "../routes.ts";
import { closeDialog, controls, showDialog } from "../view.ts";
import {
  accessLost,
  adaptationStatus,
  readActivation,
  readAdaptationJob,
  sameScope,
  updateAdaptationJob,
} from "./api.ts";
import { jobAction } from "./contracts.ts";
import type { AdaptationJob, JobAction, JobTarget, Operation } from "./contracts.ts";
import { AdaptationRecovery, outcomeUnknown } from "./recovery.ts";
import { JobView } from "./view.ts";

interface Options {
  readonly current: () => boolean;
  readonly invalid: (error: unknown) => void;
  readonly leave: () => void;
  readonly leaveLabel: string;
  readonly viewProfile: () => void;
  readonly open: (job: AdaptationJob) => void;
}

export class AdaptationPanel {
  private readonly events = new AbortController();
  private readonly recovery: AdaptationRecovery<JobAction>;
  private readonly view: JobView;
  private reading: AbortController | null = null;
  private timer: number | undefined;
  private latest: AdaptationJob | null = null;
  private job: AdaptationJob | null = null;
  private enabled = false;
  private writing = false;
  private checkingExperience = false;
  private readMessage = "";
  private operationMessage = "";

  constructor(
    private readonly root: HTMLElement,
    private readonly target: JobTarget,
    private readonly sessionId: string,
    private readonly options: Options,
  ) {
    this.recovery = new AdaptationRecovery(sessionId, target.childId, `job:${target.jobId}`, [
      "cancel",
      "retry",
    ]);
    this.view = new JobView(
      () => void this.leave(),
      options.leaveLabel,
      () => this.confirm(),
      () => void this.refresh(),
      {
        href: collectionProfileUrl().href,
        open: () => {
          if (this.current() && this.enabled && this.job?.status === "succeeded")
            options.viewProfile();
        },
      },
    );
    this.root.replaceChildren(this.view.element);
    const { signal } = this.events;
    window.addEventListener("offline", () => this.offline(), { signal });
    window.addEventListener("online", () => void this.refresh(), { signal });
    this.render();
  }

  dispose(): void {
    this.events.abort();
    this.stopRead();
    this.root.replaceChildren();
  }

  private current(): boolean {
    return !this.events.signal.aborted && this.options.current();
  }

  private stopRead(): void {
    window.clearTimeout(this.timer);
    this.reading?.abort();
    this.reading = null;
  }

  private offline(): void {
    this.stopRead();
    this.job = null;
    this.enabled = false;
    this.readMessage = "网络已断开，联网后可重新核对任务状态。";
    closeDialog();
    this.render();
  }

  private adopt(job: AdaptationJob, enabled = false): void {
    const previous = this.latest;
    if (previous && !sameScope(job, previous))
      throw new CollectionError("任务的儿童、批次或授权已变化。", 403);
    if (
      previous &&
      (job.revision < previous.revision ||
        (job.revision === previous.revision && !noLaterThan(previous.updatedAt, job.updatedAt)))
    )
      throw new CollectionError("暂未读到最新任务版本。正在重新核对。");
    this.job = this.latest = job;
    this.enabled = enabled;
    this.readMessage = "";
    if (this.recovery.pending?.kind === "cancel" && jobAction(job) !== "cancel") {
      this.recovery.pending = null;
      this.operationMessage = "";
    }
  }

  async refresh(): Promise<boolean> {
    if (!this.current() || this.reading || this.writing) return false;
    if (!navigator.onLine) {
      this.offline();
      return false;
    }
    window.clearTimeout(this.timer);
    const request = new AbortController();
    this.reading = request;
    this.render();
    const current = () => this.current() && this.reading === request;
    try {
      const job = await readAdaptationJob(this.target, request.signal);
      const enabled = await readActivation(job, request.signal);
      await checkSession(this.target.childId, request.signal, this.sessionId);
      if (!current()) return false;
      this.adopt(job, enabled);
      return enabled;
    } catch (error) {
      if (!current()) return false;
      if (accessLost(error)) this.options.invalid(error);
      else {
        this.job = null;
        this.enabled = false;
        this.readMessage = "暂未核对到当前任务状态，请重新读取。";
        closeDialog();
      }
      return false;
    } finally {
      if (current()) {
        this.reading = null;
        this.render();
        this.timer = window.setTimeout(() => void this.refresh(), 4_000);
      }
    }
  }

  private async leave(): Promise<void> {
    if (!this.current() || this.checkingExperience) return;
    if (
      this.options.leaveLabel !== "返回表达首页" ||
      this.job?.status !== "succeeded" ||
      !this.enabled
    ) {
      this.options.leave();
      return;
    }
    this.checkingExperience = true;
    this.enabled = false;
    this.stopRead();
    try {
      const ready = await this.refresh();
      if (!this.current()) return;
      if (ready && this.enabled && navigator.onLine) this.options.leave();
    } finally {
      this.checkingExperience = false;
      if (this.current()) this.render();
    }
  }

  private confirm(): void {
    const { job } = this;
    if (!job || !this.current() || this.writing || controls.dialog.open) return;
    const pending = this.recovery.pending;
    if (pending) {
      void this.write(job, pending, true);
      return;
    }
    const kind = jobAction(job);
    if (!kind) return;
    const cancel = kind === "cancel";
    const description = cancel
      ? "提交取消请求后，可以在这里查看任务的取消回执。"
      : "将重新核对授权和样本。获准后会建立与这次任务关联的新任务。";
    showDialog(
      cancel ? "取消这次适配任务？" : "重试语音档案适配？",
      [el("p", description)],
      [
        action("返回任务", closeDialog, "secondary"),
        action(
          cancel ? "确认取消任务" : "确认重试",
          () => {
            closeDialog();
            if (!this.job || this.job.revision !== job.revision || jobAction(this.job) !== kind) {
              this.operationMessage = "任务状态已更新，请重新核对后确认。";
              this.render();
              return;
            }
            void this.write(
              job,
              { kind, key: crypto.randomUUID(), expectedRevision: job.revision },
              false,
            );
          },
          cancel ? "danger" : "primary",
        ),
      ],
    );
  }

  private async write(
    job: AdaptationJob,
    operation: Operation<JobAction>,
    recovering: boolean,
  ): Promise<void> {
    if (!this.current() || this.writing || !navigator.onLine) return;
    this.stopRead();
    this.writing = true;
    const cancel = operation.kind === "cancel";
    this.operationMessage = cancel ? "正在提交取消请求…" : "正在提交重试请求…";
    this.render();
    const { signal } = this.events;
    let received = false;
    try {
      const session = await checkSession(job.childId, signal, this.sessionId);
      if (!this.current()) return;
      this.recovery.pending = operation;
      const receipt = await updateAdaptationJob(job, operation, session.csrfToken, signal);
      received = true;
      await checkSession(job.childId, signal, this.sessionId);
      if (!this.current()) return;
      if (cancel) this.adopt(receipt);
      this.recovery.pending = null;
      this.operationMessage = "";
      if (!cancel) this.options.open(receipt);
    } catch (error) {
      if (!this.current()) return;
      if (accessLost(error)) {
        this.options.invalid(error);
        return;
      }
      this.job = null;
      const status = adaptationStatus(error);
      const unknown = outcomeUnknown(error, recovering, received);
      this.recovery.pending = unknown ? operation : null;
      this.operationMessage = unknown
        ? "操作结果暂未确认。重新核对任务后，可以重试同一次操作。"
        : status === 409 || status === 422
          ? "任务状态或适配条件已变化。请核对当前状态后操作。"
          : "操作暂未完成，请重新核对任务状态。";
    } finally {
      if (this.current()) {
        this.writing = false;
        this.render();
        void this.refresh();
      }
    }
  }

  private render(): void {
    this.view.render({
      job: this.job,
      enabled: this.enabled,
      loading: !!this.reading,
      writing: this.writing,
      checkingExperience: this.checkingExperience,
      readMessage: this.readMessage,
      operationMessage: this.operationMessage,
      pending: this.recovery.pending?.kind ?? null,
    });
  }
}
