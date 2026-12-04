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
const childName = control("training-child", HTMLSpanElement);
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
const theme = control("training-theme", HTMLDivElement);
const destinations = control("training-nav", HTMLElement).querySelectorAll<HTMLAnchorElement>(
  "a[data-destination]",
);

interface TrainingBinding {
  readonly childId: string;
  readonly sessionId: string;
  readonly dataOrigin: "real" | "synthetic";
}

interface PracticeSuggestion {
  readonly href: string;
  readonly title: string;
}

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
  { kind: "initials", label: "跟我学发音", description: "声母 · 韵母 · 音节" },
  { kind: "words", label: "词语小达人", description: "看图说词 · 词汇拓展" },
  { kind: "sentences", label: practiceKinds.sentences.label, description: "组合词语 · 说完整句" },
  { kind: "scenarios", label: "社交小帮手", description: "情景对话 · 日常表达" },
] as const;

for (const { kind, label, description } of trainingEntries) {
  const link = document.createElement("a");
  link.className = "delivery-card delivery-task delivery-practice-link";
  link.href = practicePath(kind);
  const symbol = icon(practiceKinds[kind].icon);
  symbol.classList.add("delivery-symbol");
  const copy = document.createElement("div");
  const name = document.createElement("strong");
  name.textContent = label;
  const detail = document.createElement("p");
  detail.textContent = description;
  copy.append(name, detail);
  link.append(symbol, copy, icon("caret-right"));
  practiceLinks.append(link);
}

function setTrainingNavigation(childId: string | null): void {
  for (const link of destinations) {
    const path = link.dataset.destination;
    if (!path) continue;
    if (childId || path === "/" || path === "/training") {
      link.href = childId ? `${path}?${new URLSearchParams({ childId })}` : path;
      link.removeAttribute("aria-disabled");
    } else {
      link.removeAttribute("href");
      link.setAttribute("aria-disabled", "true");
    }
  }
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
  duration.textContent = `计划 ${task.minutesPerDay} 分钟`;
  content.append(name, duration);

  const state = document.createElement("span");
  state.className = "delivery-tag";
  state.dataset.status = task.status;
  state.textContent = taskStatusLabels[task.status];
  item.append(symbol, content, state);
  return item;
}

function practiceLink(href: string, label: string): HTMLAnchorElement {
  const link = document.createElement("a");
  link.className = "delivery-button";
  link.href = href;
  link.textContent = label;
  return link;
}

async function connectPractice(
  task: TaskInstance,
  card: HTMLLIElement,
  version: ReturnType<typeof readContentVersion>,
  acknowledged: Promise<void>,
  dataOrigin: TrainingBinding["dataOrigin"],
  signal: AbortSignal,
): Promise<HTMLAnchorElement | null> {
  const actions = document.createElement("div");
  actions.className = "delivery-task-practice";
  const caption = document.createElement("p");
  caption.textContent = "正在核对课程…";
  actions.append(caption);
  card.append(actions);
  try {
    const [content] = await Promise.all([version, acknowledged]);
    if (signal.aborted || !card.isConnected) return null;
    const kind = practiceKind(content.type, content.category);
    if (!kind || !content.available || !content.itemCount || content.dataOrigin !== dataOrigin) {
      caption.textContent = kind ? "课程题目或媒体暂不可用。" : "此类练习暂未开放。";
      return null;
    }
    caption.textContent = `${content.title} · 第 ${content.version} 版`;
    const href = practiceHref(kind, {
      contentVersionId: content.versionId,
      taskInstanceId: task.taskInstanceId,
    });
    const label = task.status === "in_progress" ? "继续练习" : "开始练习";
    const open = practiceLink(href, label);
    open.setAttribute("aria-label", `${task.name} · ${label}`);
    actions.append(open);
    return open;
  } catch (error: unknown) {
    if (!signal.aborted)
      caption.textContent =
        error instanceof PracticeError ? error.message : "课程暂不可用，请刷新重试。";
    return null;
  }
}

function clear(): void {
  setTrainingNavigation(null);
  calendar.hidden = true;
  childName.textContent = "";
  dateLabel.textContent = dateLabel.dateTime = "";
  theme.hidden = true;
  theme.replaceChildren();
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
  binding: TrainingBinding,
  signal: AbortSignal,
  deny: () => void,
): Promise<PracticeSuggestion | null> {
  let cursor: string | null = null;
  const visited = new Set<string>();
  try {
    do {
      const page = await catalogPage("initials", cursor, signal);
      const content = page.versions.find(
        (item) => item.dataOrigin === binding.dataOrigin && item.available && item.itemCount > 0,
      );
      if (content) {
        const current = await readChildMode(AbortSignal.any([signal, AbortSignal.timeout(15000)]));
        if (signal.aborted) return null;
        if (
          !current.data ||
          !sameId(current.data.childId, binding.childId) ||
          !sameId(current.meta.sessionId, binding.sessionId) ||
          current.data.dataOrigin !== binding.dataOrigin
        ) {
          deny();
          return null;
        }
        const href = practiceHref("initials", { contentVersionId: content.versionId });
        const suggestion = { href, title: content.title };
        showFirstPractice(suggestion);
        return suggestion;
      }
      cursor = page.cursor;
      if (cursor && visited.has(cursor)) throw new PracticeError("审核内容目录的翻页资料重复了。");
      if (cursor) visited.add(cursor);
    } while (cursor && !signal.aborted);
  } catch (error: unknown) {
    if (!signal.aborted && isAccessError(error)) deny();
  }
  return null;
}

function showFirstPractice(suggestion: PracticeSuggestion): void {
  firstPractice.replaceChildren(practiceLink(suggestion.href, `开始 ${suggestion.title}`));
  firstPractice.hidden = false;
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
  theme.textContent = "正在核对可练习的主题…";
  theme.hidden = false;
  tasks.replaceChildren(...entries.map(({ card }) => card));
  tasks.hidden = rows.length === 0;
  status.hidden = rows.length > 0;
  message.textContent = rows.length === 0 ? "今天还没有安排训练任务。" : "";
  return entries;
}

async function connectTasks(
  entries: ReturnType<typeof showTasks>,
  acknowledged: Promise<void>,
  dataOrigin: TrainingBinding["dataOrigin"],
  signal: AbortSignal,
): Promise<HTMLAnchorElement | null> {
  const versions = new Map<string, ReturnType<typeof readContentVersion>>();
  const candidates: { task: TaskInstance; open: ReturnType<typeof connectPractice> }[] = [];
  for (const { task, card } of entries) {
    if (task.status !== "scheduled" && task.status !== "in_progress") continue;
    const key = task.contentVersionId.toLowerCase();
    const version = versions.get(key) ?? readContentVersion(task.contentVersionId, signal);
    versions.set(key, version);
    candidates.push({
      task,
      open: connectPractice(task, card, version, acknowledged, dataOrigin, signal),
    });
  }
  const ordered = [
    ...candidates.filter(({ task }) => task.status === "in_progress"),
    ...candidates.filter(({ task }) => task.status === "scheduled"),
  ];
  for (const { task, open } of ordered) {
    const link = await open;
    if (signal.aborted || calendar.hidden) return null;
    if (link?.isConnected) {
      const action = task.status === "in_progress" ? "继续" : "开始";
      return practiceLink(link.href, `${action} ${task.name}`);
    }
  }
  return null;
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
  deny: () => void,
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
      deny();
      return;
    }
    await Promise.all(
      [...deliveries.values()].map((task) =>
        acknowledgeDelivery(task, mode.meta.csrfToken, signal),
      ),
    );
  } catch (error: unknown) {
    if (signal.aborted) return;
    if (isAccessError(error)) deny();
    else receipt.textContent = "暂时无法确认任务签收，请刷新重试。";
  }
}

async function load(pageSignal: AbortSignal): Promise<void> {
  refresh.disabled = true;
  let signal = pageSignal;
  let childId: string | null = null;
  let firstPracticeChoice: Promise<PracticeSuggestion | null> | undefined;
  const access = new AbortController();
  const deny = () => {
    access.abort();
    showUnavailable(true);
  };
  try {
    const mode = await readChildMode(AbortSignal.any([pageSignal, AbortSignal.timeout(15000)]));
    if (pageSignal.aborted) return;
    if (!mode.data) {
      showUnavailable(true);
      return;
    }
    const child = mode.data;
    const date = localDate(mode.meta.serverTime, child.timezone);
    signal = sessionLifetime(mode.meta, AbortSignal.any([pageSignal, access.signal]), deny);
    childId = child.childId;
    setTrainingNavigation(childId);
    practice.hidden = false;
    const binding = {
      childId: child.childId,
      sessionId: mode.meta.sessionId,
      dataOrigin: child.dataOrigin,
    };
    bindTrainingSettings(binding, signal);
    firstPracticeChoice = connectFirstPractice(binding, signal, deny);
    const rows = await readTasks(child.childId, date, signal);
    if (signal.aborted) return;
    const entries = showTasks(child.nickname, date, rows);
    const acknowledged = acknowledgeShownTasks(
      rows,
      child.childId,
      mode.meta.sessionId,
      signal,
      deny,
    );
    const taskTheme = connectTasks(entries, acknowledged, binding.dataOrigin, signal);
    await acknowledged;
    if (signal.aborted || calendar.hidden) return;
    refresh.disabled = false;
    const taskRecommendation = await taskTheme;
    const first = taskRecommendation ? null : await firstPracticeChoice;
    if (signal.aborted || calendar.hidden) return;
    if (taskRecommendation) theme.replaceChildren(taskRecommendation);
    else if (first) {
      theme.replaceChildren(practiceLink(first.href, `开始 ${first.title}`));
      if (!firstPractice.contains(document.activeElement)) firstPractice.hidden = true;
    } else theme.textContent = "暂无可推荐的训练主题。";
  } catch (error: unknown) {
    if (!signal.aborted) {
      const denied = isAccessError(error);
      if (denied) deny();
      else {
        showUnavailable(false);
        if (childId) {
          setTrainingNavigation(childId);
          practice.hidden = false;
          settings.hidden = false;
          const first = await firstPracticeChoice;
          if (!signal.aborted && first) showFirstPractice(first);
        }
      }
    }
  } finally {
    if (!pageSignal.aborted) refresh.disabled = false;
  }
}

bindReturn(back, ["/", "/reading", "/books", "/companion", "/companion/badges"]);
const reload = reloadablePage(clear, load);
refresh.addEventListener("click", reload);
reload();
