import "@fontsource-variable/noto-sans-sc";
import { AccountError, restoreSession } from "../../account/api.ts";
import type { Membership } from "../../account/contracts.ts";
import { isUuid, sameId } from "../../grants/api/primitives.ts";
import { sendClientReceipts } from "../../parent-messages/client-receipt.ts";
import { workspacePath } from "../../plans/navigation.ts";
import { DeliveryError } from "../../training-delivery/api.ts";
import { reloadablePage, sessionLifetime } from "../../training-delivery/page.ts";
import {
  canOpenInbox,
  checkpoint,
  deadLetters,
  inbox,
  inspectAction,
  markRead,
  NotificationError,
  replay,
  retryAction,
  target,
  type DeadLetter,
  type Notice,
  type Scope,
} from "./api.ts";
import "./style.css";

const time = new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium", timeStyle: "short" });
const CHECKPOINT_INTERVAL = 5000;

interface ViewState {
  readonly scope: Scope;
  readonly member: Membership;
  readonly notices: Map<string, Notice>;
  readonly cursors: Set<string>;
  readonly unread: boolean;
  asOf: string | null;
  cursor: string | null;
  busy: boolean;
  acknowledging: boolean;
}

function node<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  text?: string,
): HTMLElementTagNameMap[K] {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  return element;
}

function button(label: string, action: () => void): HTMLButtonElement {
  const element = node("button", label);
  element.type = "button";
  element.addEventListener("click", action);
  return element;
}

function link(label: string, path: string): HTMLAnchorElement {
  const element = node("a", label);
  element.href = path;
  return element;
}

function timeLabel(value: string): HTMLTimeElement {
  const element = node("time", time.format(new Date(value)));
  element.dateTime = value;
  return element;
}

function failure(error: unknown): string {
  if (error instanceof NotificationError || error instanceof AccountError) return error.message;
  return "暂时无法读取协同消息，请稍后重试。";
}

function isDenied(error: unknown): boolean {
  return (
    (error instanceof NotificationError ||
      error instanceof AccountError ||
      error instanceof DeliveryError) &&
    (error.status === 401 || error.status === 403)
  );
}

function tasksHref(organization: string, notice?: Notice): string {
  return (
    "/collaboration/tasks?" +
    new URLSearchParams({
      orgId: organization,
      ...(notice
        ? { collaborationId: notice.resourceId, assignmentRevision: String(notice.resourceVersion) }
        : {}),
    })
  );
}

export function mountCollaborationNotifications(root: HTMLElement): void {
  root.classList.add("staff-notices");
  const heading = node("header");
  const back = link("团队协同", "/collaboration/tasks");
  const account = link("账号", "/account");
  const options = node("select");
  const organization = node("label", "机构");
  organization.append(options);
  const refresh = button("刷新消息", () => reload());
  heading.append(node("h1", "协同消息"), back, organization, refresh, account);
  const status = node("p");
  status.setAttribute("role", "status");
  const controls = node("div");
  controls.className = "staff-notice-actions";
  const unreadOnly = node("input");
  unreadOnly.type = "checkbox";
  const unreadLabel = node("label", "只看未读");
  unreadLabel.prepend(unreadOnly);
  const all = button("全部标为已读", () => {
    const state = active;
    if (state?.asOf) void writeRead(state, { allBefore: state.asOf });
  });
  controls.append(unreadLabel, all);
  const list = node("ul");
  list.className = "staff-notice-list";
  const more = button("加载更多", () => {
    if (active && !active.busy && active.cursor) void loadMore(active);
  });
  const operations = node("div");
  root.replaceChildren(heading, status, controls, list, more, operations);
  let active: ViewState | null = null;

  function workspaceSource(): boolean {
    const source = new URLSearchParams(location.search).getAll("from");
    return source.length === 1 && source[0] === "therapist";
  }

  function backTo(organization?: string): void {
    const workspace = workspaceSource();
    back.textContent = workspace ? "返回康复师工作台" : "团队协同";
    if (workspace) {
      const query = organization ? `?${new URLSearchParams({ orgId: organization })}` : "";
      back.href = `/therapist${query}`;
    } else {
      back.href = organization ? tasksHref(organization) : "/collaboration/tasks";
    }
    account.href = `/account?${new URLSearchParams({ next: location.pathname + location.search })}`;
  }

  function clearContent(): void {
    active = null;
    list.replaceChildren();
    operations.replaceChildren();
    controls.hidden = more.hidden = true;
    options.disabled = true;
    backTo();
  }

  function reset(): void {
    clearContent();
    status.textContent = "正在核对机构权限…";
  }

  function render(state: ViewState): void {
    if (active !== state || state.scope.signal.aborted) return;
    list.replaceChildren();
    controls.hidden = false;
    all.disabled =
      state.busy ||
      !state.asOf ||
      (!state.cursor && ![...state.notices.values()].some((item) => item.readAt === null));
    more.hidden = state.cursor === null;
    more.disabled = state.busy;
    if (!state.notices.size)
      status.textContent = state.unread ? "暂无未读消息。" : "暂无协同消息。";
    for (const notice of state.notices.values()) {
      const derived = notice.eventType === "plan.derived";
      const item = node("li");
      const heading = node("h2", derived ? "专业计划的派生版本已发布" : "有一项协同事项分派给你");
      const meta = node("p");
      meta.append(`第 ${notice.resourceVersion} 版 · 站内送达 `, timeLabel(notice.deliveredAt));
      const received = node("p");
      if (notice.receivedAt) received.append("客户端收件 ", timeLabel(notice.receivedAt));
      else received.textContent = "等待客户端收件回执";
      received.append(notice.readAt ? " · 已读 " : " · 未读");
      if (notice.readAt) received.append(timeLabel(notice.readAt));
      const view = button(
        derived ? "查看计划版本" : "查看事项",
        () => void openNotice(state, notice),
      );
      view.disabled = state.busy;
      item.append(heading, meta, received, view);
      if (!notice.readAt) {
        const read = button(
          "标为已读",
          () => void writeRead(state, { ids: [notice.notificationId] }),
        );
        read.disabled = state.busy;
        item.append(read);
      }
      list.append(item);
    }
  }

  function page(state: ViewState, result: Awaited<ReturnType<typeof inbox>>): void {
    if (active !== state || state.scope.signal.aborted) return;
    if (result.cursor && state.cursors.has(result.cursor))
      throw new NotificationError("消息翻页位置重复。", 0);
    if (result.cursor) state.cursors.add(result.cursor);
    state.cursor = result.cursor;
    state.asOf = result.asOf ?? state.asOf;
    for (const item of result.notices)
      if (!state.notices.has(item.eventId)) state.notices.set(item.eventId, item);
    status.textContent = "";
    render(state);
    void acknowledge(state);
  }

  async function acknowledge(state: ViewState): Promise<void> {
    if (active !== state || state.scope.signal.aborted || state.acknowledging) return;
    const selected = [...state.notices.values()]
      .filter((notice) => !notice.receivedAt)
      .slice(0, 100);
    if (!selected.length) return;
    state.acknowledging = true;
    try {
      const receipts = await sendClientReceipts(
        selected,
        state.scope.csrf,
        state.scope.signal,
        state.scope.organization,
      );
      if (state.scope.signal.aborted || active !== state) return;
      for (const receipt of receipts) {
        const item = state.notices.get(receipt.eventId);
        if (item && sameId(receipt.notificationId, item.notificationId)) {
          state.notices.set(receipt.eventId, {
            ...item,
            receivedAt: receipt.receivedAt,
            readAt: receipt.readAt,
          });
        }
      }
      render(state);
    } catch (error: unknown) {
      if (!state.scope.signal.aborted && active === state && isDenied(error)) {
        clearContent();
        status.textContent = "当前账号已经失去该机构的收件权限。";
      }
    } finally {
      state.acknowledging = false;
    }
  }

  async function operate(state: ViewState, run: () => Promise<void>): Promise<void> {
    if (active !== state || state.scope.signal.aborted || state.busy) return;
    state.busy = true;
    render(state);
    try {
      await run();
    } catch (error: unknown) {
      if (state.scope.signal.aborted || active !== state) return;
      if (isDenied(error)) clearContent();
      status.textContent = failure(error);
    } finally {
      state.busy = false;
      render(state);
    }
  }

  async function loadMore(state: ViewState): Promise<void> {
    const cursor = state.cursor;
    if (!cursor) return;
    await operate(state, async () => page(state, await inbox(state.scope, cursor, state.unread)));
  }

  async function openNotice(state: ViewState, notice: Notice): Promise<void> {
    await operate(state, async () => {
      const authorized = await target(state.scope, notice);
      if (active !== state || state.scope.signal.aborted) return;
      if (!authorized.readAt) await markRead(state.scope, { ids: [authorized.notificationId] });
      if (active !== state || state.scope.signal.aborted) return;
      location.assign(
        authorized.eventType === "plan.derived"
          ? workspacePath(
              "/therapist/plans",
              authorized.childId,
              authorized.orgId,
              authorized.resourceId,
            )
          : tasksHref(state.scope.organization, authorized),
      );
    });
  }

  async function writeRead(
    state: ViewState,
    selector: { ids: readonly string[] } | { allBefore: string },
  ): Promise<void> {
    await operate(state, async () => {
      await markRead(state.scope, selector);
      if (active === state && !state.scope.signal.aborted) reload();
    });
  }

  function watch(state: ViewState, original: string): void {
    let timer = 0;
    async function tick(): Promise<void> {
      if (active !== state || state.scope.signal.aborted) return;
      try {
        const latest = await checkpoint(state.scope);
        if (active !== state || state.scope.signal.aborted) return;
        if (!state.busy && latest !== original) {
          reload();
          return;
        }
        void acknowledge(state);
      } catch (error: unknown) {
        if (state.scope.signal.aborted || active !== state) return;
        clearContent();
        status.textContent = failure(error);
        if (!isDenied(error)) {
          timer = window.setTimeout(reload, CHECKPOINT_INTERVAL);
          return;
        }
        return;
      }
      timer = window.setTimeout(() => void tick(), CHECKPOINT_INTERVAL);
    }
    state.scope.signal.addEventListener("abort", () => window.clearTimeout(timer), { once: true });
    timer = window.setTimeout(() => void tick(), CHECKPOINT_INTERVAL);
  }

  const reload = reloadablePage(reset, async (pageSignal) => {
    if (!navigator.onLine) {
      status.textContent = "网络已断开，重新联网后会核对机构与账号。";
      return;
    }
    let signal = pageSignal;
    try {
      const session = await restoreSession(
        AbortSignal.any([pageSignal, AbortSignal.timeout(15000)]),
      );
      pageSignal.throwIfAborted();
      const now = Date.parse(session.meta.serverTime);
      const available = session.data.roles.includes("child")
        ? []
        : session.data.memberships.filter(
            (member) =>
              member.status === "active" &&
              Date.parse(member.expiresAt) > now &&
              canOpenInbox(member),
          );
      const choices = new URLSearchParams(location.search).getAll("orgId");
      const requested = choices[0];
      const member =
        choices.length === 0 && available.length === 1
          ? available[0]
          : choices.length === 1 && isUuid(requested)
            ? available.find((entry) => sameId(entry.orgId, requested))
            : undefined;
      const placeholder = node("option", "选择机构");
      placeholder.value = "";
      placeholder.disabled = true;
      options.replaceChildren(
        placeholder,
        ...available.map((entry) => {
          const option = node("option", entry.orgId);
          option.value = entry.orgId;
          return option;
        }),
      );
      options.disabled = available.length === 0;
      if (!member) {
        options.selectedIndex = 0;
        status.textContent = available.length
          ? "请选择有收件权限的机构。"
          : "当前账号没有可查看的协同收件箱。";
        return;
      }
      options.value = member.orgId;
      backTo(member.orgId);
      signal = sessionLifetime(session.meta, pageSignal, () => {
        clearContent();
        status.textContent = "当前登录已过期，请重新验证。";
      });
      const scope = {
        organization: member.orgId,
        recipient: session.data.userId,
        session: session.meta.sessionId,
        csrf: session.meta.csrfToken,
        signal,
      };
      const state: ViewState = {
        scope,
        member,
        notices: new Map(),
        cursors: new Set(),
        unread: unreadOnly.checked,
        asOf: null,
        cursor: null,
        busy: false,
        acknowledging: false,
      };
      const result = await inbox(scope, null, state.unread);
      signal.throwIfAborted();
      active = state;
      page(state, result);
      if (result.checkpoint) watch(state, result.checkpoint);
      if (member.actions.includes(inspectAction))
        mountDeadLetters(operations, state, () => active === state);
    } catch (error: unknown) {
      if (!signal.aborted) status.textContent = failure(error);
    }
  });
  options.addEventListener("change", () => {
    if (!isUuid(options.value)) return;
    const query = new URLSearchParams({ orgId: options.value });
    if (workspaceSource()) query.set("from", "therapist");
    history.replaceState(history.state, "", `${location.pathname}?${query}`);
    reload();
  });
  unreadOnly.addEventListener("change", reload);
  window.addEventListener("online", reload);
  window.addEventListener("offline", reload);
  window.addEventListener("popstate", reload);
  reload();
}

function mountDeadLetters(root: HTMLElement, state: ViewState, visible: () => boolean): void {
  const section = node("section");
  section.className = "staff-dead-letters";
  section.append(node("h2", "投递死信"));
  const feedback = node("p");
  feedback.setAttribute("role", "status");
  const list = node("ul");
  let cursor: string | null = null;
  const keys = new Map<string, string>();
  let busy = false;
  const more = button("更多死信", () => void load(true));
  const refresh = button("读取死信", () => void load(false));
  more.hidden = true;
  section.append(refresh, feedback, list, more);
  root.append(section);

  async function load(append: boolean): Promise<void> {
    if (busy || !visible() || state.scope.signal.aborted) return;
    busy = refresh.disabled = more.disabled = true;
    try {
      const result = await deadLetters(state.scope, append ? cursor : null);
      if (!visible() || state.scope.signal.aborted) return;
      if (!append) list.replaceChildren();
      cursor = result.cursor;
      more.hidden = cursor === null;
      for (const dead of result.items) list.append(item(dead));
      feedback.textContent = !list.childElementCount ? "当前范围内没有待处置的死信。" : "";
    } catch (error: unknown) {
      if (visible() && !state.scope.signal.aborted) {
        if (isDenied(error)) list.replaceChildren();
        feedback.textContent = failure(error);
      }
    } finally {
      busy = refresh.disabled = more.disabled = false;
    }
  }

  function item(dead: DeadLetter): HTMLLIElement {
    const entry = node("li");
    entry.append(
      node("p", `${dead.eventType} · 第 ${dead.resourceVersion} 版 · ${dead.attempts} 次尝试`),
    );
    const meta = node("p");
    meta.append(dead.reasonCode, " · ", timeLabel(dead.deadAt));
    entry.append(meta);
    if (state.member.actions.includes(retryAction)) {
      const buttonNode = button("重新排队", () => {
        if (window.confirm("确认按原事件、原收件人重新排队？")) void queue(dead, buttonNode, entry);
      });
      entry.append(buttonNode);
    }
    return entry;
  }

  async function queue(
    dead: DeadLetter,
    buttonNode: HTMLButtonElement,
    entry: HTMLElement,
  ): Promise<void> {
    if (!visible() || state.scope.signal.aborted || buttonNode.disabled) return;
    const identity = `${dead.eventId}:${dead.revision}`;
    const key = keys.get(identity) ?? crypto.randomUUID();
    keys.set(identity, key);
    buttonNode.disabled = true;
    try {
      await replay(state.scope, dead, key);
      if (!visible() || state.scope.signal.aborted) return;
      keys.delete(identity);
      entry.remove();
      feedback.textContent = "已排队，送达结果由投递回执确认。";
    } catch (error: unknown) {
      if (visible() && !state.scope.signal.aborted) {
        if (isDenied(error)) list.replaceChildren();
        feedback.textContent = failure(error);
      }
    } finally {
      buttonNode.disabled = false;
    }
  }
}

const template = document.querySelector<HTMLElement>("[data-collaboration-notifications]");
if (template) mountCollaborationNotifications(template);
