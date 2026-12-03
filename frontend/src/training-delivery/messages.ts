import { restoreSession } from "../account/api.ts";
import type { IdentityResponse } from "../account/contracts.ts";
import { isUuid, noLaterThan, sameId, sameSet } from "../grants/api/primitives.ts";
import { sendClientReceipts } from "../parent-messages/client-receipt.ts";
import { notificationTarget } from "../parent-messages/notification-target.ts";
import { sameSession } from "../plans/navigation.ts";
import {
  DeliveryError,
  markNotificationsRead,
  readInboxCheckpoint,
  readNotifications,
} from "./api.ts";
import type { MarkReadSelection, Notification } from "./contracts.ts";
import {
  bindReturn,
  control,
  icon,
  isAccessError,
  reloadablePage,
  sessionLifetime,
} from "./page.ts";

interface Inbox {
  readonly session: IdentityResponse;
  readonly signal: AbortSignal;
  readonly notices: Map<string, Notification>;
  readonly cursors: Set<string>;
  readonly unconfirmed: Map<string, Notification>;
  readonly asOf: string | null;
  cursor: string | null;
  canMarkRead: boolean;
  busy: boolean;
  acknowledging: boolean;
}

const back = control("messages-back", HTMLAnchorElement);
const refresh = control("messages-refresh", HTMLButtonElement);
const status = control("messages-status", HTMLDivElement);
const message = control("messages-message", HTMLParagraphElement);
const account = control("messages-account", HTMLAnchorElement);
const list = control("messages-list", HTMLUListElement);
const actions = control("messages-actions", HTMLDivElement);
const more = control("messages-more", HTMLButtonElement);
const all = control("messages-all", HTMLButtonElement);
const feedback = control("messages-feedback", HTMLParagraphElement);
const dateFormat = new Intl.DateTimeFormat("zh-CN", {
  dateStyle: "medium",
  timeStyle: "short",
  timeZone: "Asia/Shanghai",
});
let inbox: Inbox | null = null;
const SYNC_INTERVAL_MS = 5000;

async function readGuardian(signal: AbortSignal): Promise<IdentityResponse> {
  const session = await restoreSession(AbortSignal.any([signal, AbortSignal.timeout(15000)]));
  const { data, meta } = session;
  if (
    data.status !== "active" ||
    !data.roles.includes("guardian") ||
    data.roles.includes("child") ||
    !isUuid(data.userId) ||
    !isUuid(meta.sessionId) ||
    !noLaterThan(meta.serverTime, meta.sessionExpiresAt) ||
    noLaterThan(meta.sessionExpiresAt, meta.serverTime)
  ) {
    throw new DeliveryError(403);
  }
  return session;
}

async function confirmGuardian(state: Inbox): Promise<IdentityResponse> {
  const current = await readGuardian(state.signal);
  if (
    !sameSession(state.session, current) ||
    !sameSet(state.session.data.guardianChildIds, current.data.guardianChildIds)
  ) {
    throw new DeliveryError(403);
  }
  return current;
}

function renderNotice(state: Inbox, notice: Notification): HTMLLIElement {
  const item = document.createElement("li");
  item.className = "delivery-card delivery-notice";
  item.dataset.notificationId = notice.notificationId;
  item.dataset.unread = String(notice.readAt === null);
  const target = notificationTarget(notice);
  const symbol = icon(target?.icon ?? "chats-circle");
  symbol.classList.add("delivery-symbol");

  const details = document.createElement("div");
  const title = document.createElement("h2");
  title.textContent = target?.title ?? "站内消息";
  const metadata = document.createElement("p");
  const time = document.createElement("time");
  time.dateTime = notice.createdAt;
  time.textContent = dateFormat.format(new Date(notice.createdAt));
  metadata.append(notice.readAt === null ? "未读" : "已读", " · ", time);
  if (target) metadata.append(` · 第 ${notice.resourceVersion} 版`);
  details.append(title, metadata);
  item.append(symbol, details);

  const controls = document.createElement("div");
  controls.className = "delivery-notice-actions";
  if (target) {
    const link = document.createElement("a");
    link.className = "delivery-button delivery-view";
    link.href = target.href;
    link.textContent = target.label;
    link.addEventListener("click", (event) => {
      if (
        event.defaultPrevented ||
        event.altKey ||
        event.ctrlKey ||
        event.metaKey ||
        event.shiftKey ||
        notice.readAt !== null ||
        !state.canMarkRead ||
        state.busy
      )
        return;
      event.preventDefault();
      void markRead(state, { ids: [notice.notificationId] }, target.href);
    });
    controls.append(link);
  }
  if (notice.readAt === null && state.canMarkRead) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "delivery-button delivery-mark";
    button.textContent = "标为已读";
    button.addEventListener("click", () => void markRead(state, { ids: [notice.notificationId] }));
    controls.append(button);
  }
  if (controls.hasChildNodes()) item.append(controls);
  return item;
}

function clear(): void {
  inbox = null;
  list.hidden = actions.hidden = more.hidden = all.hidden = account.hidden = true;
  list.replaceChildren();
  list.removeAttribute("aria-busy");
  status.hidden = false;
  message.textContent = "正在核对家长账号…";
  feedback.textContent = "";
  refresh.disabled = false;
}

function showUnavailable(accessDenied: boolean): void {
  clear();
  message.textContent = accessDenied
    ? "当前没有可查看的消息。请核对家长账号和访问权限。"
    : "暂时无法读取消息，请刷新重试。";
  account.hidden = !accessDenied;
}

function updateControls(state: Inbox): void {
  list.hidden = state.notices.size === 0;
  status.hidden = !list.hidden;
  message.textContent = list.hidden ? "暂无消息。" : "";
  more.hidden = state.cursor === null;
  all.hidden =
    !state.canMarkRead ||
    state.asOf === null ||
    (more.hidden && ![...state.notices.values()].some((notice) => notice.readAt === null));
  actions.hidden = more.hidden && all.hidden;
  all.disabled = more.disabled = refresh.disabled = state.busy;
  list.setAttribute("aria-busy", String(state.busy));
  for (const button of list.querySelectorAll<HTMLButtonElement>(".delivery-mark")) {
    button.disabled = state.busy;
  }
}

function showPage(state: Inbox, rows: readonly Notification[], cursor: string | null): void {
  if (cursor && state.cursors.has(cursor)) throw new DeliveryError(0);
  if (cursor) state.cursors.add(cursor);
  state.cursor = cursor;
  for (const notice of rows) {
    const key = notice.notificationId.toLowerCase();
    const childId = notice.childId;
    if (state.notices.has(key)) continue;
    if (childId && !state.session.data.guardianChildIds.some((id) => sameId(id, childId))) continue;
    state.notices.set(key, notice);
    state.unconfirmed.set(key, notice);
    list.append(renderNotice(state, notice));
  }
  updateControls(state);
  void acknowledgeVisible(state);
}

async function acknowledgeVisible(state: Inbox): Promise<void> {
  if (inbox !== state || state.signal.aborted || state.acknowledging || !state.unconfirmed.size)
    return;
  state.acknowledging = true;
  try {
    const current = await confirmGuardian(state);
    const selected = [...state.unconfirmed.values()].slice(0, 100);
    const receipts = await sendClientReceipts(selected, current.meta.csrfToken, state.signal);
    if (state.signal.aborted || inbox !== state) return;
    for (const receipt of receipts) state.unconfirmed.delete(receipt.notificationId.toLowerCase());
  } catch (error: unknown) {
    if (!state.signal.aborted && inbox === state && isAccessError(error)) showUnavailable(true);
  } finally {
    state.acknowledging = false;
  }
}

async function run(state: Inbox, operation: () => Promise<void>, failure: string): Promise<void> {
  if (inbox !== state || state.busy || state.signal.aborted) return;
  state.busy = true;
  feedback.textContent = "";
  updateControls(state);
  try {
    await operation();
  } catch (error: unknown) {
    if (state.signal.aborted) return;
    if (isAccessError(error)) showUnavailable(true);
    else feedback.textContent = failure;
  } finally {
    if (inbox === state) {
      state.busy = false;
      updateControls(state);
    }
  }
}

async function markRead(state: Inbox, selection: MarkReadSelection, href?: string): Promise<void> {
  if (!state.canMarkRead) return;
  await run(
    state,
    async () => {
      const current = await confirmGuardian(state);
      if (state.signal.aborted) return;
      try {
        await markNotificationsRead(selection, current.meta.csrfToken, state.signal);
      } catch (error: unknown) {
        if (state.signal.aborted || !(error instanceof DeliveryError) || error.status !== 405)
          throw error;
        state.canMarkRead = false;
        for (const button of list.querySelectorAll(".delivery-mark")) button.remove();
        feedback.textContent = "当前服务未开放标为已读。";
        if (href) location.assign(href);
        return;
      }
      if (state.signal.aborted || inbox !== state) return;
      if (href) location.assign(href);
      else reload();
    },
    "暂时无法确认已读，请重试。",
  );
}

function watchInbox(state: Inbox, checkpoint: string): void {
  let timer = 0;

  async function sync(): Promise<void> {
    if (state.signal.aborted) return;
    try {
      const current = await readInboxCheckpoint(state.session.meta.sessionId, state.signal);
      if (state.signal.aborted) return;
      if (!state.busy && (inbox !== state || current !== checkpoint)) {
        reload();
        return;
      }
      void acknowledgeVisible(state);
    } catch (error: unknown) {
      if (state.signal.aborted) return;
      const accessDenied = isAccessError(error);
      showUnavailable(accessDenied);
      if (accessDenied) return;
    }
    timer = window.setTimeout(() => void sync(), SYNC_INTERVAL_MS);
  }

  state.signal.addEventListener("abort", () => window.clearTimeout(timer), { once: true });
  timer = window.setTimeout(() => void sync(), SYNC_INTERVAL_MS);
}

async function load(pageSignal: AbortSignal): Promise<void> {
  if (!navigator.onLine) {
    showUnavailable(false);
    message.textContent = "网络已断开，恢复后会核对账号并同步消息。";
    return;
  }
  refresh.disabled = true;
  try {
    const session = await readGuardian(pageSignal);
    if (pageSignal.aborted) return;
    const signal = sessionLifetime(session.meta, pageSignal, () => showUnavailable(true));
    const page = await readNotifications(session.data.userId, null, signal);
    if (signal.aborted) return;
    inbox = {
      session,
      signal,
      notices: new Map(),
      cursors: new Set(),
      unconfirmed: new Map(),
      asOf: page.asOf,
      cursor: null,
      canMarkRead: page.canMarkRead,
      busy: false,
      acknowledging: false,
    };
    showPage(inbox, page.notifications, page.cursor);
    if (page.checkpoint) watchInbox(inbox, page.checkpoint);
  } catch (error: unknown) {
    if (!pageSignal.aborted) showUnavailable(isAccessError(error));
  } finally {
    if (!pageSignal.aborted) refresh.disabled = false;
  }
}

bindReturn(back, ["/parent", "/parent/me", "/parent/training", "/family", "/children"]);
const reload = reloadablePage(clear, load);
refresh.addEventListener("click", reload);
window.addEventListener("online", reload);
window.addEventListener("offline", reload);
more.addEventListener("click", () => {
  const state = inbox;
  const cursor = state?.cursor;
  if (!state || !cursor) return;
  void run(
    state,
    async () => {
      const current = await confirmGuardian(state);
      if (state.signal.aborted) return;
      const page = await readNotifications(current.data.userId, cursor, state.signal);
      if (!state.signal.aborted) showPage(state, page.notifications, page.cursor);
    },
    "暂时无法加载更多消息，请重试。",
  );
});
all.addEventListener("click", () => {
  if (inbox?.asOf) void markRead(inbox, { allBefore: inbox.asOf });
});
reload();
