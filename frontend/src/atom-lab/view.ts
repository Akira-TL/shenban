import { audioPath, type Action, type Job, type State } from "./api.ts";

export type Screen =
  | { phase: "checking" }
  | { phase: "ready"; state: State }
  | { phase: "signedOut" }
  | { phase: "error"; message: string };

function element<K extends keyof HTMLElementTagNameMap>(
  id: string,
  tag: K,
): HTMLElementTagNameMap[K] {
  const node = document.getElementById(`atom-${id}`);
  if (!node || node.tagName.toLowerCase() !== tag) throw new Error(`找不到联测控件 ${id}`);
  return node as HTMLElementTagNameMap[K];
}

const connection = element("connection", "p");
const lastSeen = element("last-seen", "p");
const seenAt = element("seen-at", "time");
const task = element("task", "section");
const jobStatus = element("job", "p");
const audio = element("audio", "audio");
const audioError = element("audio-error", "p");
const actionMessage = element("action-message", "p");
const login = element("login", "a");
export const retry = element("retry", "button");
export const buttons = {
  play: element("play", "button"),
  record: element("record", "button"),
  stop: element("stop", "button"),
};

export const actionLabels: Record<Action, string> = {
  play: "播放测试音",
  record: "录音",
  stop: "停止",
};

const statuses = {
  queued: "指令已排队。",
  running: "指令已下发，等待设备回执。",
  stopping: "正在停止，等待设备确认。",
  stopped: "已停止，设备已确认。",
  failed: "失败。",
  cancelled: "已取消。",
  unknown: "结果未确认。",
} satisfies Record<Exclude<Job["status"], "completed">, string>;

const seenFormat = new Intl.DateTimeFormat("zh-CN", {
  year: "numeric",
  month: "numeric",
  day: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hourCycle: "h23",
});

export function canSend(action: Action, state: State | null): boolean {
  if (!state) return false;
  const status = state.job?.status;
  const stoppable = status === "queued" || status === "running";
  if (action === "stop") return stoppable;
  return state.online && !stoppable && status !== "stopping";
}

function describeJob(job: Job | null): string {
  if (!job) return "当前没有任务。";
  if (job.status !== "completed") return `${actionLabels[job.action]}${statuses[job.status]}`;
  if (job.action === "play") {
    return "设备已回报播放完成，请设备旁的人员确认是否听到测试音。";
  }
  const samples =
    job.sampleCount === null
      ? "样本数未上报。"
      : `共 ${job.sampleCount.toLocaleString("zh-CN")} 个音频样本。`;
  return `录音已完成，${samples}${job.audioAvailable ? "" : "录音暂不可回听。"}`;
}

function setText(node: HTMLElement, text: string): void {
  if (node.textContent !== text) node.textContent = text;
}

function renderAudio(job: Job | null): void {
  const source = job?.action === "record" && job.audioAvailable ? audioPath(job) : null;
  if (audio.getAttribute("src") === source) return;
  setText(audioError, "");
  audio.hidden = source === null;
  if (source === null) {
    audio.removeAttribute("src");
    audio.load();
  } else {
    audio.setAttribute("src", source);
  }
}

audio.addEventListener("error", () => {
  if (audio.hasAttribute("src")) setText(audioError, "无法回听录音，请刷新页面后重试。");
});

function describeConnection(screen: Screen): string {
  switch (screen.phase) {
    case "checking":
      return "正在读取设备状态…";
    case "signedOut":
      return "请登录声伴账号，登录后返回本页。";
    case "error":
      return screen.message;
    case "ready":
      return screen.state.online ? "设备在线" : "设备离线";
  }
}

export function render(screen: Screen, pending: Action | null, notice: string): void {
  const state = screen.phase === "ready" ? screen.state : null;
  setText(connection, describeConnection(screen));
  connection.dataset.online = String(state?.online === true);
  login.hidden = screen.phase !== "signedOut";
  retry.hidden = screen.phase !== "error";

  const reportedAt = state?.lastSeenAt ?? "";
  const timestamp = Date.parse(reportedAt);
  lastSeen.hidden = !Number.isFinite(timestamp);
  if (!lastSeen.hidden) {
    seenAt.dateTime = reportedAt;
    setText(seenAt, seenFormat.format(timestamp));
  }

  task.hidden = state === null;
  setText(jobStatus, state ? describeJob(state.job) : "");
  for (const action of ["play", "record", "stop"] as const) {
    buttons[action].disabled = pending !== null || !canSend(action, state);
  }
  setText(actionMessage, pending ? `正在提交${actionLabels[pending]}请求…` : notice);
  if (pending !== null) audio.pause();
  renderAudio(state?.job ?? null);
}
