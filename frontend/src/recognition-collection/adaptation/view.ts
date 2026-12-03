import { action, el, icon } from "../../reading/ui/dom.ts";
import { jobAction, phases } from "./contracts.ts";
import type { AdaptationJob, JobAction } from "./contracts.ts";
import "./styles.css";

const stages = [
  { waiting: "等待分析样本", active: "正在分析样本", done: "样本已分析", label: "样本分析" },
  { waiting: "等待模型准备", active: "正在准备模型", done: "模型已准备", label: "模型准备" },
  { waiting: "等待训练", active: "正在训练", done: "训练已完成", label: "训练" },
  { waiting: "等待验证", active: "正在验证", done: "验证已通过", label: "验证" },
] as const;

const errors = new Map([
  ["ADAPTATION_INPUT_CHANGED", "任务使用的样本或适配条件已变化。"],
  ["ADAPTATION_RUNTIME_UNAVAILABLE", "适配程序或共用识别模型当前不可用。"],
  ["ADAPTATION_POLICY_UNAVAILABLE", "当前没有可用的获准适配配置。"],
  ["ADAPTATION_AUTHORIZATION_LOST", "任务执行所需的授权已失效。"],
  ["ADAPTATION_WORKER_INTERRUPTED", "适配执行服务已中断。"],
  ["ADAPTATION_EXECUTION_FAILED", "适配程序执行失败。"],
  ["ADAPTATION_TIMEOUT", "适配任务已超过执行时限。"],
  ["ADAPTATION_QUALITY_REJECTED", "候选档案未达到验证或复测要求。"],
  ["ADAPTATION_RESULT_UNAVAILABLE", "未收到可用的适配结果。"],
  ["ADAPTATION_STOP_UNCONFIRMED", "执行服务未能确认任务已停止。"],
  ["CONSENT_REVOKED", "适配用途授权已失效。"],
]);

const dates = new Intl.DateTimeFormat("zh-CN", { dateStyle: "short", timeStyle: "short" });
const actionLabels = { cancel: "取消任务", retry: "重试适配" } as const;
const recoveryLabels = { cancel: "重试本次取消", retry: "重试本次请求" } as const;

function summary(job: AdaptationJob, enabled: boolean): readonly [string, string] {
  switch (job.status) {
    case "queued":
      return ["适配任务已排队", "任务正在等待开始。你可以先离开，任务会继续。"];
    case "running":
      return [
        "正在适配语音档案",
        job.phase ? "你可以先离开，任务会继续。" : "暂未收到执行阶段。你可以先离开，任务会继续。",
      ];
    case "cancelling":
      return ["正在取消任务", "取消请求已记录，正在等待执行回执。"];
    case "succeeded":
      if (enabled) return ["专属识别档案已就绪", "你可以在表达中使用它。"];
      return job.resultRef
        ? ["候选档案已核验", "当前尚未核对到该任务对应的已启用档案。"]
        : ["适配任务已完成", "候选档案回执暂不可读取。"];
    case "failed": {
      const code = job.errorCode;
      return [
        "适配暂未完成",
        code ? (errors.get(code) ?? `适配服务报告失败（${code}）。`) : "适配服务报告失败。",
      ];
    }
    case "cancelled":
      return ["适配任务已取消", "你可以返回采集计划查看已确认的样本。"];
  }
}

function showStages(list: HTMLElement, job: AdaptationJob): void {
  const position = job.phase ? phases.indexOf(job.phase) : -1;
  const completed = job.status === "succeeded" && job.resultRef ? stages.length : position;
  const inProgress = job.status === "running" && position !== -1;
  const knownWaiting = job.status === "queued" || inProgress;
  list.replaceChildren(
    ...stages.map((stage, index) => {
      const done = index < completed;
      const active = inProgress && index === position;
      const label = done
        ? stage.done
        : active
          ? stage.active
          : knownWaiting
            ? stage.waiting
            : stage.label;
      const row = el("li");
      row.dataset.stage = done ? "done" : active ? "active" : "waiting";
      if (active) row.setAttribute("aria-current", "step");
      row.append(
        icon(done ? "check-circle" : active ? "play-circle" : "circle"),
        el("span", label),
      );
      return row;
    }),
  );
}

function showFacts(list: HTMLElement, job: AdaptationJob): void {
  const { inputSnapshot } = job;
  const data = [
    ["共用识别模型版本", inputSnapshot.modelRevision],
    ["训练样本", `${inputSnapshot.trainingSamples} 条`],
    ["验证样本", `${inputSnapshot.validationSamples} 条`],
    ["复测样本", `${inputSnapshot.testSamples} 条`],
    ["状态更新时间", dates.format(new Date(job.updatedAt))],
    ["任务标识", job.jobId],
  ];
  if (job.parentJobId) data.push(["原任务标识", job.parentJobId]);
  if (job.readyEvent) {
    data.push(
      ["已验证的候选版本", `第 ${job.readyEvent.version} 版`],
      ["验证事件编号", job.readyEvent.eventId],
    );
  }
  list.replaceChildren(...data.flatMap(([label, value]) => [el("dt", label), el("dd", value)]));
}

interface JobState {
  readonly job: AdaptationJob | null;
  readonly enabled: boolean;
  readonly loading: boolean;
  readonly writing: boolean;
  readonly checkingExperience: boolean;
  readonly readMessage: string;
  readonly operationMessage: string;
  readonly pending: JobAction | null;
}

interface ProfileLink {
  readonly href: string;
  readonly open: () => void;
}

function updateText(node: HTMLElement, value: string): void {
  if (node.textContent !== value) node.textContent = value;
}

export class JobView {
  readonly element = el("div", undefined, "adaptation-job");
  private readonly ring = el("div", undefined, "adaptation-ring");
  private readonly headline = el("h2");
  private readonly description = el("p");
  private readonly progress = el("p", undefined, "adaptation-progress");
  private readonly stages = el("ol", undefined, "adaptation-stages surface");
  private readonly details = el("details", undefined, "adaptation-details");
  private readonly facts = el("dl");
  private readonly feedback = el("p", undefined, "adaptation-feedback");
  private readonly leave: HTMLButtonElement;
  private readonly profile = el("a", "查看档案", "adaptation-outline");
  private readonly operate: HTMLButtonElement;
  private readonly refresh: HTMLButtonElement;
  private previous: AdaptationJob | null = null;

  constructor(
    leave: () => void,
    private readonly leaveLabel: string,
    operate: () => void,
    refresh: () => void,
    private readonly profileLink: ProfileLink,
  ) {
    const ringCenter = el("span", undefined, "adaptation-wave");
    ringCenter.setAttribute("aria-hidden", "true");
    for (let index = 0; index < 5; index++) ringCenter.append(el("span"));
    this.ring.append(ringCenter);
    const live = el("div");
    live.setAttribute("aria-live", "polite");
    live.setAttribute("aria-atomic", "true");
    live.append(this.headline, this.description);
    const intro = el("div", undefined, "adaptation-intro");
    intro.append(this.ring, live, this.progress);
    this.stages.setAttribute("aria-label", "适配阶段");
    this.details.append(el("summary", "查看任务详情"), this.facts);
    this.feedback.setAttribute("role", "status");
    this.leave = action(leaveLabel, leave, "primary");
    this.profile.addEventListener("click", (event) => {
      if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey)
        return;
      event.preventDefault();
      profileLink.open();
    });
    this.operate = action("", operate, "adaptation-outline");
    this.refresh = action("重新读取任务", refresh, "adaptation-outline");
    const actions = el("div", undefined, "adaptation-job-actions");
    actions.append(this.leave, this.profile, this.operate, this.refresh);
    this.element.append(intro, this.stages, this.details, this.feedback, actions);
  }

  render(state: JobState): void {
    const { job, enabled, loading, writing, checkingExperience, readMessage, pending } = state;
    const [title, description] = job
      ? summary(job, enabled)
      : readMessage
        ? ["任务状态待核对", readMessage]
        : ["正在读取适配任务…", ""];
    updateText(this.headline, title);
    updateText(this.description, description);
    const ready = job?.status === "succeeded" && enabled;
    const experience = ready && this.leaveLabel === "返回表达首页";
    updateText(
      this.leave,
      checkingExperience ? "正在核对档案…" : experience ? "体验实时表达" : this.leaveLabel,
    );
    this.leave.disabled = checkingExperience;
    this.profile.hidden = !ready;
    if (ready) this.profile.href = this.profileLink.href;
    else this.profile.removeAttribute("href");
    this.description.hidden = !description;
    const active =
      job?.status === "queued" || job?.status === "running" || job?.status === "cancelling";
    const value = job?.progress ?? null;
    this.ring.dataset.quantified = String(value !== null);
    this.ring.style.setProperty("--adaptation-value", value === null ? "0%" : `${value}%`);
    const hasProgress = active || value !== null;
    this.ring.setAttribute("aria-hidden", String(!hasProgress));
    this.ring.setAttribute("role", hasProgress ? "progressbar" : "presentation");
    this.ring.setAttribute("aria-label", "适配任务进度");
    if (value === null) this.ring.removeAttribute("aria-valuenow");
    else this.ring.setAttribute("aria-valuenow", String(value));
    this.progress.hidden = !hasProgress;
    updateText(this.progress, value === null ? "进度未定量" : `进度 ${value}%`);
    this.stages.hidden = this.details.hidden = !job;
    const previous = this.previous;
    if (
      job &&
      (previous?.revision !== job.revision ||
        previous.updatedAt !== job.updatedAt ||
        previous.readyEvent?.eventId !== job.readyEvent?.eventId ||
        previous.readyEvent?.version !== job.readyEvent?.version)
    ) {
      showStages(this.stages, job);
      showFacts(this.facts, job);
    } else if (!job) {
      this.stages.replaceChildren();
      this.facts.replaceChildren();
      this.details.open = false;
    }
    this.previous = job;
    const kind = job ? jobAction(job) : null;
    const label = pending ? recoveryLabels[pending] : kind ? actionLabels[kind] : "";
    this.operate.hidden = !label || !job;
    this.operate.disabled = writing || !navigator.onLine;
    if (!pending && kind) this.operate.setAttribute("aria-haspopup", "dialog");
    else this.operate.removeAttribute("aria-haspopup");
    updateText(this.operate, label);
    this.refresh.hidden = !!job || !readMessage;
    this.refresh.disabled = loading || writing || !navigator.onLine;
    const message = state.operationMessage || (pending ? "上次操作结果暂未确认。" : "");
    updateText(this.feedback, message);
    this.feedback.hidden = !message;
  }
}
