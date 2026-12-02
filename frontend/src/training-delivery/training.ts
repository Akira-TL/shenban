import { readChildMode } from "../child-workspace/session.ts";
import { sameId } from "../grants/api/primitives.ts";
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

function taskCard(task: TaskInstance): HTMLLIElement {
  const item = document.createElement("li");
  item.className = "delivery-card delivery-task";
  item.dataset.taskInstanceId = task.taskInstanceId;
  item.dataset.planVersionId = task.planVersionId;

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

function clear(): void {
  calendar.hidden = true;
  childName.textContent = "";
  dateLabel.textContent = dateLabel.dateTime = "";
  tasks.hidden = true;
  tasks.replaceChildren();
  receipt.textContent = "";
  status.hidden = false;
  message.textContent = "正在核对儿童模式…";
  activate.hidden = true;
  refresh.disabled = false;
}

function showUnavailable(accessDenied: boolean): void {
  clear();
  message.textContent = accessDenied
    ? "请家长在孩子管理中开启儿童模式，再查看训练任务。"
    : "暂时无法读取训练任务，请刷新重试。";
  activate.hidden = !accessDenied;
}

function showTasks(name: string, date: string, rows: readonly TaskInstance[]): void {
  childName.textContent = name;
  dateLabel.dateTime = date;
  dateLabel.textContent = dateFormat.format(new Date(`${date}T00:00:00Z`));
  calendar.hidden = false;
  tasks.replaceChildren(...rows.map(taskCard));
  tasks.hidden = rows.length === 0;
  status.hidden = rows.length > 0;
  message.textContent = rows.length === 0 ? "今天还没有安排训练任务。" : "";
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
  try {
    const mode = await readChildMode(AbortSignal.any([pageSignal, AbortSignal.timeout(15000)]));
    if (pageSignal.aborted) return;
    if (!mode.data) {
      showUnavailable(true);
      return;
    }
    const child = mode.data;
    const date = localDate(mode.meta.serverTime, child.timezone);
    const signal = sessionLifetime(mode.meta, pageSignal, () => showUnavailable(true));
    const rows = await readTasks(child.childId, date, signal);
    if (signal.aborted) return;
    showTasks(child.nickname, date, rows);
    await acknowledgeShownTasks(rows, child.childId, mode.meta.sessionId, signal);
  } catch (error: unknown) {
    if (!pageSignal.aborted) showUnavailable(isAccessError(error));
  } finally {
    if (!pageSignal.aborted) refresh.disabled = false;
  }
}

bindReturn(back, ["/", "/reading"]);
const reload = reloadablePage(clear, load);
refresh.addEventListener("click", reload);
reload();
