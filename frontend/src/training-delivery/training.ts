import { readChildMode } from "../child-workspace/session.ts";
import { sameId } from "../grants/api/primitives.ts";
import { catalogPage, readContentVersion } from "../practice/api/catalog.ts";
import { PracticeError } from "../practice/api/transport.ts";
import { practiceHref, practiceKind, practiceKinds, practicePath } from "../practice/routes.ts";
import { bindTrainingSettings } from "../practice/settings.ts";
import { acknowledgeDelivery, DeliveryError, readTasks } from "./api.ts";
import { taskStatusLabels } from "./contracts.ts";
import type { TaskInstance } from "./contracts.ts";
import {
  bindReturn,
  control,
  icon,
  isAccessError,
  reloadablePage,
  sessionLifetime,
} from "./page.ts";

const back = control("training-back", HTMLAnchorElement);
const refresh = control("training-refresh", HTMLButtonElement);
const calendar = control("training-day", HTMLElement);
const childName = control("training-child", HTMLParagraphElement);
const dateLabel = control("training-date", HTMLTimeElement);
const status = control("training-status", HTMLDivElement);
const message = control("training-message", HTMLParagraphElement);
const activate = control("training-activate", HTMLAnchorElement);
const tasks = control("training-tasks", HTMLUListElement);
const receipt = control("training-receipt", HTMLParagraphElement);
const practice = control("training-practice", HTMLElement);
const practiceLinks = control("training-practice-links", HTMLDivElement);
const firstPractice = control("training-first-practice", HTMLDivElement);
const settings = control("training-settings", HTMLButtonElement);

function localDate(serverTime: string, timeZone: string): string {
  const local = new Intl.DateTimeFormat("en-CA", {
    timeZone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(new Date(serverTime));
  const year = local.find((part) => part.type === "year")?.value;
  const month = local.find((part) => part.type === "month")?.value;
  const day = local.find((part) => part.type === "day")?.value;
  if (!year || !month || !day) throw new DeliveryError(0);
  return `${year.padStart(4, "0")}-${month}-${day}`;
}

const dateFormat = new Intl.DateTimeFormat("zh-CN", { dateStyle: "full", timeZone: "UTC" });

const trainingEntries = [
  { kind: "initials", label: "发音练习" },
  { kind: "words", label: practiceKinds.words.label },
  { kind: "sentences", label: practiceKinds.sentences.label },
  { kind: "scenarios", label: practiceKinds.scenarios.label },
] as const;

for (const { kind, label } of trainingEntries) {
  const link = document.createElement("a");
  link.className = "delivery-card delivery-task delivery-practice-link";
  link.href = practicePath(kind);
  const symbol = icon(practiceKinds[kind].icon);
  symbol.classList.add("delivery-symbol");
  const name = document.createElement("span");
  name.textContent = label;
  link.append(symbol, name, icon("caret-right"));
  practiceLinks.append(link);
}

function taskCard(task: TaskInstance): HTMLLIElement {
  const item = document.createElement("li");
  item.className = "delivery-card delivery-task";
  item.dataset.taskInstanceId = task.taskInstanceId;
  item.dataset.planVersionId = task.planVersionId;
  item.dataset.contentVersionId = task.contentVersionId;

  const symbol = icon(task.status === "completed" ? "check-circle" : "list-checks");
  symbol.classList.add("delivery-symbol");
  const content = document.createElement("div");
  const name = document.createElement("h3");
  name.textContent = task.name;
  const duration = document.createElement("p");
  duration.textContent = `${task.minutesPerDay} 分钟`;
  content.append(name, duration);

  const state = document.createElement("span");
  state.className = "delivery-tag";
  state.dataset.status = task.status;
  state.textContent = taskStatusLabels[task.status];
  item.append(symbol, content, state);
  return item;
}

async function connectPractice(
  task: TaskInstance,
  card: HTMLLIElement,
  version: ReturnType<typeof readContentVersion>,
  acknowledged: Promise<void>,
  signal: AbortSignal,
): Promise<void> {
  const actions = document.createElement("div");
  actions.className = "delivery-task-practice";
  const caption = document.createElement("p");
  caption.textContent = "正在核对课程…";
  actions.append(caption);
  card.append(actions);
  try {
    const [content] = await Promise.all([version, acknowledged]);
    if (signal.aborted || !card.isConnected) return;
    const kind = practiceKind(content.type, content.category);
    if (!kind || !content.available || !content.itemCount) {
      caption.textContent = kind ? "课程题目或媒体暂不可用。" : "此类练习暂未开放。";
      return;
    }
    caption.textContent = `${content.title} · 第 ${content.version} 版`;
    const open = document.createElement("a");
    open.className = "delivery-button";
    open.textContent = task.status === "in_progress" ? "继续练习" : "开始练习";
    open.setAttribute("aria-label", `${task.name} · ${open.textContent}`);
    open.href = practiceHref(kind, {
      contentVersionId: content.versionId,
      taskInstanceId: task.taskInstanceId,
    });
    actions.append(open);
  } catch (error: unknown) {
    if (!signal.aborted)
      caption.textContent =
        error instanceof PracticeError ? error.message : "课程暂不可用，请刷新重试。";
  }
}

function clear(): void {
  calendar.hidden = true;
  childName.textContent = "";
  dateLabel.textContent = dateLabel.dateTime = "";
  tasks.hidden = true;
  tasks.replaceChildren();
  practice.hidden = true;
  firstPractice.replaceChildren();
  firstPractice.hidden = true;
  settings.hidden = true;
  receipt.textContent = "";
  status.hidden = false;
  message.textContent = "正在核对儿童模式…";
  activate.hidden = true;
  refresh.disabled = false;
}

async function connectFirstPractice(
  binding: {
    readonly childId: string;
    readonly sessionId: string;
    readonly dataOrigin: "real" | "synthetic";
  },
  signal: AbortSignal,
): Promise<void> {
  let cursor: string | null = null;
  const visited = new Set<string>();
  try {
    do {
      const page = await catalogPage("initials", cursor, signal);
      const content = page.versions.find(
        (item) => item.dataOrigin === binding.dataOrigin && item.available && item.itemCount > 0,
      );
      if (content) {
        const current = await readChildMode(signal);
        if (
          signal.aborted ||
          !current.data ||
          !sameId(current.data.childId, binding.childId) ||
          !sameId(current.meta.sessionId, binding.sessionId)
        )
          return;
        const start = document.createElement("a");
        start.className = "delivery-button";
        start.href = practiceHref("initials", { contentVersionId: content.versionId });
        start.textContent = `开始 ${content.title}`;
        firstPractice.replaceChildren(start);
        firstPractice.hidden = false;
        return;
      }
      cursor = page.cursor;
      if (cursor && visited.has(cursor)) throw new PracticeError("审核内容目录的翻页资料重复了。");
      if (cursor) visited.add(cursor);
    } while (cursor && !signal.aborted);
  } catch {
    if (!signal.aborted) firstPractice.hidden = true;
  }
}

function showUnavailable(accessDenied: boolean): void {
  clear();
  message.textContent = accessDenied
    ? "请家长在孩子管理中开启儿童模式，再查看训练任务。"
    : "暂时无法读取训练任务，请刷新重试。";
  activate.hidden = !accessDenied;
}

function showTasks(name: string, date: string, rows: readonly TaskInstance[]) {
  const entries = rows.map((task) => ({ task, card: taskCard(task) }));
  childName.textContent = name;
  dateLabel.dateTime = date;
  dateLabel.textContent = dateFormat.format(new Date(`${date}T00:00:00Z`));
  calendar.hidden = false;
  tasks.replaceChildren(...entries.map(({ card }) => card));
  tasks.hidden = rows.length === 0;
  status.hidden = rows.length > 0;
  message.textContent = rows.length === 0 ? "今天还没有安排训练任务。" : "";
  return entries;
}

function connectTasks(
  entries: ReturnType<typeof showTasks>,
  acknowledged: Promise<void>,
  signal: AbortSignal,
): void {
  const versions = new Map<string, ReturnType<typeof readContentVersion>>();
  for (const { task, card } of entries) {
    if (task.status !== "scheduled" && task.status !== "in_progress") continue;
    const key = task.contentVersionId.toLowerCase();
    const version = versions.get(key) ?? readContentVersion(task.contentVersionId, signal);
    versions.set(key, version);
    void connectPractice(task, card, version, acknowledged, signal);
  }
}

async function afterPaint(): Promise<void> {
  await new Promise<void>((resolve) => {
    requestAnimationFrame(() => requestAnimationFrame(() => resolve()));
  });
}

async function acknowledgeShownTasks(
  rows: readonly TaskInstance[],
  childId: string,
  sessionId: string,
  signal: AbortSignal,
): Promise<void> {
  const deliveries = new Map(
    rows
      .filter(({ status }) => status !== "withdrawn" && status !== "expired")
      .map((task) => [task.deliveryId.toLowerCase(), task]),
  );
  if (deliveries.size === 0) return;
  await afterPaint();
  if (signal.aborted || document.hidden || tasks.hidden) return;

  try {
    const mode = await readChildMode(AbortSignal.any([signal, AbortSignal.timeout(15000)]));
    if (signal.aborted || document.hidden) return;
    if (
      !mode.data ||
      !sameId(mode.data.childId, childId) ||
      !sameId(mode.meta.sessionId, sessionId)
    ) {
      showUnavailable(true);
      return;
    }
    await Promise.all(
      [...deliveries.values()].map((task) =>
        acknowledgeDelivery(task, mode.meta.csrfToken, signal),
      ),
    );
  } catch (error: unknown) {
    if (signal.aborted) return;
    if (isAccessError(error)) showUnavailable(true);
    else receipt.textContent = "暂时无法确认任务签收，请刷新重试。";
  }
}

async function load(pageSignal: AbortSignal): Promise<void> {
  refresh.disabled = true;
  let signal = pageSignal;
  let verified = false;
  try {
    const mode = await readChildMode(AbortSignal.any([pageSignal, AbortSignal.timeout(15000)]));
    if (pageSignal.aborted) return;
    if (!mode.data) {
      showUnavailable(true);
      return;
    }
    const child = mode.data;
    const date = localDate(mode.meta.serverTime, child.timezone);
    signal = sessionLifetime(mode.meta, pageSignal, () => showUnavailable(true));
    verified = true;
    practice.hidden = false;
    const binding = {
      childId: child.childId,
      sessionId: mode.meta.sessionId,
      dataOrigin: child.dataOrigin,
    };
    bindTrainingSettings(binding, signal);
    void connectFirstPractice(binding, signal);
    const rows = await readTasks(child.childId, date, signal);
    if (signal.aborted) return;
    const entries = showTasks(child.nickname, date, rows);
    const acknowledged = acknowledgeShownTasks(rows, child.childId, mode.meta.sessionId, signal);
    connectTasks(entries, acknowledged, signal);
    await acknowledged;
  } catch (error: unknown) {
    if (!signal.aborted) {
      const denied = isAccessError(error);
      showUnavailable(denied);
      if (verified && !denied) {
        practice.hidden = false;
        settings.hidden = false;
      }
    }
  } finally {
    if (!pageSignal.aborted) refresh.disabled = false;
  }
}

bindReturn(back, ["/", "/reading"]);
const reload = reloadablePage(clear, load);
refresh.addEventListener("click", reload);
reload();
