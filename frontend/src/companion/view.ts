import { selectionPath } from "../child-context/selection.ts";
import type { ChildMode } from "../child-workspace/session.ts";
import { completionHref } from "../practice/routes.ts";
import { taskStatusLabels, type TaskInstance } from "../training-delivery/contracts.ts";
import { control, icon } from "../training-delivery/page.ts";
import type { TrainingCompletion, TrainingHistory } from "./api.ts";
import { showChildNavigation } from "./navigation.ts";
import { companionCollectionPath, companionVoicePath } from "./routes.ts";
import "./style.css";

const back = control("companion-back", HTMLAnchorElement);
export const refresh = control("companion-refresh", HTMLButtonElement);
const recognition = control("companion-b01", HTMLAnchorElement);
const voice = control("companion-g01", HTMLAnchorElement);
const gate = control("companion-status", HTMLElement);
const message = control("companion-message", HTMLParagraphElement);
const activate = control("companion-activate", HTMLAnchorElement);
const hero = control("companion-hero", HTMLElement);
const childName = control("companion-child", HTMLHeadingElement);
const greeting = control("companion-greeting", HTMLElement);
const stats = control("companion-stats", HTMLDListElement);
const completedToday = control("companion-completed-today", HTMLElement);
const streak = control("companion-streak", HTMLElement);
const taskSection = control("companion-tasks", HTMLElement);
const taskStatus = control("companion-tasks-status", HTMLParagraphElement);
const taskDate = control("companion-task-date", HTMLTimeElement);
const taskList = control("companion-task-list", HTMLUListElement);
const training = control("companion-training", HTMLAnchorElement);
const historySection = control("companion-history", HTMLElement);
const historyStatus = control("companion-history-status", HTMLParagraphElement);
const historyList = control("companion-history-list", HTMLUListElement);

const formatDay = new Intl.DateTimeFormat("zh-CN", { dateStyle: "long", timeZone: "UTC" });

function dateLabel(day: string): string {
  return formatDay.format(new Date(`${day}T00:00:00Z`));
}

function setProfile(link: HTMLAnchorElement, path: string | null): void {
  if (path) {
    link.href = path;
    link.removeAttribute("aria-disabled");
  } else {
    link.removeAttribute("href");
    link.setAttribute("aria-disabled", "true");
  }
}

export function showGate(text = "正在核对儿童模式…", accessDenied = false): void {
  back.href = "/";
  setProfile(recognition, null);
  setProfile(voice, null);
  showChildNavigation(null, "我的");
  training.removeAttribute("href");
  hero.hidden = stats.hidden = taskSection.hidden = historySection.hidden = true;
  childName.textContent = completedToday.textContent = streak.textContent = "";
  greeting.textContent = "";
  taskDate.hidden = true;
  taskDate.dateTime = taskDate.textContent = "";
  taskList.replaceChildren();
  historyList.replaceChildren();
  gate.hidden = false;
  activate.hidden = !accessDenied;
  message.textContent = text;
  refresh.disabled = false;
}

export function showChild(child: ChildMode): void {
  const { childId, nickname } = child;
  back.href = selectionPath(childId);
  setProfile(recognition, companionCollectionPath(childId));
  setProfile(voice, companionVoicePath(childId));
  showChildNavigation(childId, "我的");
  training.href = `/training?${new URLSearchParams({ childId })}`;
  childName.textContent = `${nickname}的训练记录`;
  greeting.textContent = "想练习时，可以从今日任务开始。";
  gate.hidden = true;
  hero.hidden = taskSection.hidden = historySection.hidden = false;
  showList(taskList, taskStatus, [], "正在读取今日任务…");
  showList(historyList, historyStatus, [], "正在读取训练足迹…");
}

function showList(
  list: HTMLUListElement,
  status: HTMLParagraphElement,
  entries: readonly HTMLLIElement[],
  empty: string,
): void {
  list.replaceChildren(...entries);
  list.hidden = entries.length === 0;
  status.hidden = entries.length !== 0;
  status.textContent = entries.length ? "" : empty;
}

function card(symbol: string, title: string, description: string) {
  const row = document.createElement("li");
  row.className = "delivery-card";
  const mark = icon(symbol);
  mark.classList.add("delivery-symbol");
  const copy = document.createElement("div");
  const heading = document.createElement("h3");
  heading.textContent = title;
  const detail = document.createElement("p");
  detail.textContent = description;
  copy.append(heading, detail);
  row.append(mark, copy);
  return { row, copy };
}

function taskCard(task: TaskInstance): HTMLLIElement {
  const symbol = task.status === "completed" ? "check-circle" : "list-checks";
  const { row } = card(symbol, task.name, `计划练习 ${task.minutesPerDay} 分钟`);
  row.classList.add("delivery-task");
  row.dataset.taskInstanceId = task.taskInstanceId;
  const state = document.createElement("span");
  state.className = "delivery-tag";
  state.dataset.status = task.status;
  state.textContent = taskStatusLabels[task.status];
  row.append(state);
  return row;
}

export function showTasks(date: string, tasks: readonly TaskInstance[] | null): void {
  taskDate.dateTime = date;
  taskDate.textContent = dateLabel(date);
  taskDate.hidden = false;
  showList(
    taskList,
    taskStatus,
    tasks?.map(taskCard) ?? [],
    tasks ? "今天还没有安排训练任务。" : "暂时无法读取今日任务，请刷新重试。",
  );
}

function durationLabel(milliseconds: number): string {
  if (milliseconds > 0 && milliseconds < 1000) return "不到 1 秒";
  const seconds = Math.floor(milliseconds / 1000);
  const minutes = Math.floor(seconds / 60);
  return minutes ? `${minutes} 分 ${seconds % 60} 秒` : `${seconds} 秒`;
}

function completionCard(completion: TrainingCompletion): HTMLLIElement {
  const { summary, trainingSessionId, taskInstanceId } = completion;
  const title = taskInstanceId ? "训练任务" : "自由练习";
  const duration = durationLabel(summary.effectiveDurationMs);
  const description = `有效练习 ${duration} · 完成 ${summary.completedItemCount} 题`;
  const { row, copy } = card("check-circle", title, description);
  row.classList.add("companion-completion");
  row.dataset.completionEventId = completion.completionEventId;
  const day = document.createElement("time");
  day.dateTime = summary.completedOn;
  day.textContent = dateLabel(summary.completedOn);
  copy.prepend(day);
  const link = document.createElement("a");
  link.className = "delivery-button";
  link.href = completionHref(trainingSessionId);
  link.textContent = "查看回执";
  link.setAttribute("aria-label", `查看${day.textContent}${title}的回执`);
  row.append(link);
  return row;
}

export function showHistory(snapshot: TrainingHistory | null): void {
  if (snapshot) {
    if (snapshot.completedToday > 0) greeting.textContent = "今天的练习已经记下来了！";
    completedToday.textContent = `${snapshot.completedToday} 次`;
    streak.textContent = `${snapshot.consecutiveTrainingDays} 天`;
    stats.hidden = false;
  }
  showList(
    historyList,
    historyStatus,
    snapshot?.completions.map(completionCard) ?? [],
    snapshot
      ? "还没有训练足迹。完成训练后，记录会出现在这里。"
      : "暂时无法获取训练足迹，请刷新重试。",
  );
}
