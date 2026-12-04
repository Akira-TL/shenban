import {
  RecognitionApi,
  type AudioExpression,
  type AudioSource,
  type InferenceJob,
} from "./api.ts";
import {
  expressionArt,
  expressionBack,
  expressionHeader,
  expressionIcon,
} from "../expression-confirmation/stage.ts";
import "./style.css";

function element<K extends keyof HTMLElementTagNameMap>(tag: K, cls: string, text?: string) {
  const node = document.createElement(tag);
  node.className = cls;
  if (text) node.textContent = text;
  return node;
}

function action(label: string, cls: string): HTMLButtonElement {
  const button = element("button", cls, label);
  button.type = "button";
  return button;
}

function wait(signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    if (signal.aborted) {
      resolve();
      return;
    }
    const cancel = () => {
      window.clearTimeout(timer);
      resolve();
    };
    const timer = window.setTimeout(() => {
      signal.removeEventListener("abort", cancel);
      resolve();
    }, 500);
    signal.addEventListener("abort", cancel, { once: true });
  });
}

interface Attempt {
  readonly api: RecognitionApi;
  readonly createKey: string;
  readonly startKey: string;
  creationRequested: boolean;
  expressionId: string | null;
  failed: InferenceJob | null;
  retry: { parent: string; key: string } | null;
  cancel: { revision: number; key: string } | null;
}

type RetryAction = "query" | "retry";
interface StatusOptions {
  readonly retry?: RetryAction;
  readonly stopping?: boolean;
  readonly running?: boolean;
}

export interface RecognizedAudio extends AudioSource {
  readonly expressionId: string;
  readonly expressionRevision: number;
  readonly text: string;
  readonly candidates: AudioExpression["candidates"];
}

const failures: Readonly<Record<string, string>> = {
  NO_TRANSCRIPT: "这次没有得到可核对的文字。你可以重试，也可以直接打字。",
  INFERENCE_TIMEOUT: "这次识别超过了处理时限。你可以重试这段录音。",
  INFERENCE_ACCESS_LOST: "录音权限或个人识别档案已变化，请核对后重试。",
  INFERENCE_INPUT_UNAVAILABLE: "原录音已不可用。可以返回后重新录音，或直接打字。",
};

export class RecognitionDialog {
  private readonly dialog = element("dialog", "expression-stage c03-dialog");
  private readonly title = element("h2", "c03-title");
  private readonly description = element("p", "c03-description");
  private readonly phase = element("p", "c03-stage");
  private readonly typing = action("直接打字", "expression-primary");
  private readonly retry = action("查询原任务", "expression-primary");
  private readonly back = expressionBack("取消识别并返回");
  private attempt: Attempt | null = null;
  private request: AbortController | null = null;
  private retryAction: RetryAction | null = null;

  constructor(
    private readonly ready: (audio: RecognizedAudio) => void,
    private readonly fallback: (cancelled: boolean) => void,
    private readonly returned?: () => void,
  ) {
    this.title.id = "c03-title";
    this.title.tabIndex = -1;
    this.dialog.setAttribute("aria-labelledby", this.title.id);
    const received = element("p", "c03-received");
    received.append(expressionIcon("check"), "录音已提交");
    const current = element("div", "c03-current");
    current.setAttribute("role", "status");
    current.setAttribute("aria-atomic", "true");
    current.append(this.phase, this.description);
    const steps = element("section", "expression-panel c03-steps");
    steps.append(received, current);
    const body = element("div", "expression-scroll c03-body");
    body.append(expressionArt(), this.title, steps);
    const controls = element("footer", "expression-actions");
    controls.append(this.retry, this.typing);
    this.dialog.append(expressionHeader("声伴", this.back), body, controls);
    this.back.addEventListener("click", () => void this.stop(false));
    this.typing.addEventListener("click", () => void this.stop(true));
    this.retry.addEventListener("click", () => {
      this.title.focus();
      void this.run(this.retryAction === "retry");
    });
    this.dialog.addEventListener("cancel", (event) => {
      event.preventDefault();
      void this.stop(false);
    });
  }

  get active(): boolean {
    return this.attempt !== null;
  }

  open(source: AudioSource): void {
    this.suspend();
    this.attempt = {
      api: new RecognitionApi(source),
      createKey: crypto.randomUUID(),
      startKey: crypto.randomUUID(),
      creationRequested: false,
      expressionId: null,
      failed: null,
      retry: null,
      cancel: null,
    };
    if (!this.dialog.isConnected) document.body.append(this.dialog);
    this.dialog.showModal();
    void this.run(false);
    this.title.focus();
  }

  suspend(): void {
    this.request?.abort();
    this.request = null;
    this.attempt = null;
    if (this.dialog.open) this.dialog.close();
  }

  private show(title: string, message: string, phase: string, options: StatusOptions = {}): void {
    if (this.title.textContent !== title) this.title.textContent = title;
    if (this.description.textContent !== message) this.description.textContent = message;
    if (this.phase.textContent !== phase) this.phase.textContent = phase;
    this.retry.hidden = !options.retry;
    this.retryAction = options.retry ?? null;
    this.retry.textContent = options.retry === "retry" ? "重试识别" : "查询原任务";
    this.typing.classList.toggle("expression-primary", !options.retry);
    this.typing.classList.toggle("expression-secondary", Boolean(options.retry));
    this.typing.disabled = options.stopping === true;
    this.back.disabled = options.stopping === true;
    this.dialog.toggleAttribute("data-running", options.running === true);
  }

  private begin(): AbortSignal {
    this.request?.abort();
    this.request = new AbortController();
    return this.request.signal;
  }

  private current(attempt: Attempt, signal: AbortSignal): boolean {
    return !signal.aborted && this.attempt === attempt && this.dialog.open && !document.hidden;
  }

  private async run(restart: boolean): Promise<void> {
    const attempt = this.attempt;
    if (!attempt) return;
    const signal = this.begin();
    const api = attempt.api;
    this.show("准备识别", "结果出来后，你可以先核对。", "正在核对录音");
    try {
      await api.check(signal);
      if (!this.current(attempt, signal)) return;
      if (!attempt.expressionId) {
        const existing = attempt.creationRequested
          ? await api.recover(attempt.createKey, signal)
          : null;
        if (!this.current(attempt, signal)) return;
        attempt.creationRequested = true;
        const created = existing ?? (await api.create(attempt.createKey, signal));
        if (!this.current(attempt, signal)) return;
        attempt.expressionId = created.id;
      }
      const expression = await api.read(attempt.expressionId, signal);
      if (!this.current(attempt, signal)) return;
      const old = attempt.failed;
      let job = expression.job;
      if (expression.status === "submitted") {
        job = await api.start(expression, attempt.startKey, signal);
      } else if (restart && old && expression.status === "failed" && old.id === job) {
        if (attempt.retry?.parent !== job)
          attempt.retry = { parent: job, key: crypto.randomUUID() };
        job = (await api.retry(old, attempt.retry.key, signal)).id;
      } else if (expression.status === "cancelled") {
        this.show("识别已取消", "可以直接打字，或返回重录。", "已取消");
        return;
      }
      if (!job) throw new Error("暂未取得这次识别的任务编号。");
      if (this.current(attempt, signal)) await this.monitor(attempt, expression.id, job, signal);
    } catch (error: unknown) {
      if (!this.current(attempt, signal)) return;
      this.show(
        "暂时无法识别",
        error instanceof Error ? error.message : "请查询原操作。",
        "状态待核对",
        { retry: "query" },
      );
    }
  }

  private async monitor(
    attempt: Attempt,
    id: string,
    jobId: string,
    signal: AbortSignal,
  ): Promise<void> {
    const started = performance.now();
    const deadline = AbortSignal.timeout(30_000);
    const budget = AbortSignal.any([signal, deadline]);
    let phase = "任务状态待核对";
    try {
      while (this.current(attempt, signal) && !deadline.aborted) {
        const job = await attempt.api.readJob(jobId, id, budget);
        if (!this.current(attempt, signal)) return;
        if (deadline.aborted) break;
        if (job.status === "succeeded") {
          const result = await attempt.api.read(id, budget);
          await attempt.api.check(budget);
          if (!this.current(attempt, signal)) return;
          if (deadline.aborted) break;
          if (
            result.status !== "awaiting_confirmation" ||
            result.job !== jobId ||
            result.revision !== job.resultRevision ||
            !result.text
          )
            throw new Error("任务已变化，请重新核对这段录音。");
          const audio = {
            ...attempt.api.source,
            expressionId: id,
            expressionRevision: result.revision,
            text: result.text,
            candidates: result.candidates,
          };
          this.suspend();
          this.ready(audio);
          return;
        }
        if (job.status === "failed" || job.status === "cancelled") {
          attempt.failed = job.status === "failed" ? job : null;
          this.show(
            job.status === "failed" ? "这次识别未完成" : "识别已取消",
            (job.error && failures[job.error]) || "可以重新录音，或直接打字。",
            job.status === "failed" ? "未得到可核对的结果" : "已取消",
            job.status === "failed" ? { retry: "retry" } : {},
          );
          return;
        }
        const elapsed = performance.now() - started;
        phase = job.status === "queued" ? "等待识别" : "正在识别";
        this.show(
          "正在理解你的表达…",
          elapsed >= 15_000 ? "本次需要更长时间，可以直接打字。" : "结果出来后，你可以先核对。",
          phase,
          { running: job.status === "running" },
        );
        await wait(budget);
      }
    } catch (error: unknown) {
      if (!deadline.aborted) throw error;
    }
    if (this.current(attempt, signal))
      this.show("等待时间有点长", "可以查询本次任务、取消或直接打字。", phase, { retry: "query" });
  }

  private async stop(toText: boolean): Promise<void> {
    const attempt = this.attempt;
    if (!attempt || this.typing.disabled) return;
    this.title.focus();
    const signal = this.begin();
    this.show("正在取消", "稍候核对这次任务。", "提交取消", { stopping: true });
    try {
      await attempt.api.check(signal);
      let id = attempt.expressionId;
      if (!id && attempt.creationRequested)
        id = (await attempt.api.recover(attempt.createKey, signal))?.id ?? null;
      if (!this.current(attempt, signal)) return;
      if (id) {
        const current = await attempt.api.read(id, signal);
        if (!this.current(attempt, signal)) return;
        if (current.status !== "cancelled") {
          if (attempt.cancel?.revision !== current.revision)
            attempt.cancel = { revision: current.revision, key: crypto.randomUUID() };
          await attempt.api.cancel(current, attempt.cancel.key, signal);
        }
      }
      if (!this.current(attempt, signal)) return;
      this.suspend();
      if (toText) this.fallback(true);
      else this.returned?.();
    } catch {
      if (!this.current(attempt, signal)) return;
      if (toText) {
        this.suspend();
        this.fallback(false);
      } else {
        this.show("取消状态待核对", "可以再次取消，也可以直接打字。", "等待服务确认");
      }
    }
  }
}
