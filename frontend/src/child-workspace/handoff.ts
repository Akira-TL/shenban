import { readChild } from "../children/api.ts";
import { readGrantManagementContext } from "../grants/api/management.ts";
import { restoreSession } from "../account/api.ts";
import { isUuid } from "../grants/api/primitives.ts";
import { activateChildMode, readChildMode } from "./session.ts";

function control<T extends HTMLElement>(id: string, kind: new () => T): T {
  const node = document.getElementById(id);
  if (!(node instanceof kind)) throw new Error("儿童模式的确认窗口缺少必要控件。");
  return node;
}

const dialog = control("child-mode-dialog", HTMLDialogElement);
const title = control("child-mode-heading", HTMLElement);
const info = control("child-mode-info", HTMLElement);
const feedback = control("child-mode-feedback", HTMLElement);
const confirm = control("child-mode-confirm", HTMLButtonElement);
const cancel = control("child-mode-cancel", HTMLButtonElement);
const recover = control("child-mode-recover", HTMLButtonElement);
const account = control("child-mode-account", HTMLAnchorElement);
let request: AbortController | null = null;
let selected: string | null = null;
let sessionId: string | null = null;
let guardianId: string | null = null;
let sent = false;

function current(id: string, controller: AbortController): boolean {
  return (
    request === controller &&
    !controller.signal.aborted &&
    selected === id &&
    dialog.open &&
    !document.hidden &&
    new URLSearchParams(location.search).get("childId") === id
  );
}

function close(): void {
  const id = selected;
  request?.abort();
  request = null;
  selected = null;
  sessionId = guardianId = null;
  sent = false;
  dialog.close();
  info.textContent = feedback.textContent = "";
  if (!document.hidden && id)
    document
      .querySelector<HTMLElement>(`button[data-child-mode="${CSS.escape(id)}"]:enabled`)
      ?.focus({ preventScroll: true });
}

function destination(id: string): void {
  location.replace("/?childId=" + encodeURIComponent(id));
}

async function inspect(id: string, controller: AbortController): Promise<void> {
  confirm.disabled = true;
  feedback.textContent = "正在核对当前账号与孩子…";
  try {
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(15000)]);
    const workspace = await readChildMode(signal);
    if (!current(id, controller)) return;
    if (workspace.data) {
      if (workspace.data.childId !== id)
        throw new Error("当前儿童模式已绑定另一位孩子，请返回账号核对。");
      destination(id);
      return;
    }
    const identity = await restoreSession(signal);
    if (!current(id, controller)) return;
    if (
      identity.meta.sessionId !== workspace.meta.sessionId ||
      (sessionId && sessionId !== identity.meta.sessionId) ||
      (guardianId && guardianId !== identity.data.userId)
    )
      throw new Error("当前登录账号已改变，请重新打开孩子档案。");
    const [child, management] = await Promise.all([
      readChild(id, signal),
      readGrantManagementContext(id, identity.data.userId, signal),
    ]);
    if (!current(id, controller)) return;
    if (
      child.data.childId !== id ||
      child.data.status !== "active" ||
      !child.data.capabilities.includes("expression.text") ||
      child.data.dataOrigin !== management.data.dataOrigin
    )
      throw new Error("这位孩子的必要服务授权尚未就绪。");
    sessionId = identity.meta.sessionId;
    guardianId = identity.data.userId;
    info.textContent =
      "这台设备将切换为" + child.data.nickname + "的儿童模式。返回家长管理时需要重新登录。";
    feedback.textContent = "";
    confirm.disabled = false;
    confirm.hidden = false;
    cancel.hidden = false;
    recover.hidden = account.hidden = true;
    sent = false;
  } catch (error: unknown) {
    if (current(id, controller)) {
      feedback.textContent = error instanceof Error ? error.message : "暂时无法核对，请重试。";
      recover.hidden = account.hidden = false;
    }
  }
}

async function activate(): Promise<void> {
  const id = selected;
  const controller = request;
  if (
    !id ||
    !controller ||
    !current(id, controller) ||
    confirm.disabled ||
    sent ||
    !sessionId ||
    !guardianId
  )
    return;
  confirm.disabled = true;
  cancel.disabled = true;
  try {
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(15000)]);
    const identity = await restoreSession(signal);
    if (!current(id, controller)) return;
    if (identity.meta.sessionId !== sessionId || identity.data.userId !== guardianId)
      throw new Error("登录账号已改变，请重新核对。");
    sent = true;
    feedback.textContent = "正在进入儿童模式…";
    const reply = await activateChildMode(id, identity.meta.csrfToken, signal);
    if (!current(id, controller)) return;
    if (!reply.data || reply.meta.sessionId === sessionId)
      throw new Error("需要核对本次切换结果。");
    destination(id);
  } catch (error: unknown) {
    if (!current(id, controller)) return;
    confirm.hidden = true;
    recover.hidden = account.hidden = false;
    cancel.hidden = sent;
    cancel.disabled = false;
    feedback.textContent = sent
      ? "请核对这台设备现在使用的模式，再继续。"
      : error instanceof Error
        ? error.message
        : "暂时无法切换，请重新核对。";
    recover.focus();
  }
}

document.getElementById("children-app")?.addEventListener("click", (event) => {
  const button =
    event.target instanceof Element
      ? event.target.closest<HTMLButtonElement>("button[data-child-mode]")
      : null;
  const id = button?.dataset.childMode;
  if (
    !button ||
    button.disabled ||
    !isUuid(id) ||
    document.hidden ||
    dialog.open ||
    new URLSearchParams(location.search).get("childId") !== id
  )
    return;
  request = new AbortController();
  selected = id;
  sent = false;
  cancel.disabled = false;
  confirm.hidden = cancel.hidden = false;
  recover.hidden = account.hidden = true;
  info.textContent = "";
  dialog.showModal();
  title.focus();
  void inspect(id, request);
});
confirm.addEventListener("click", () => void activate());
cancel.addEventListener("click", close);
recover.addEventListener("click", () => {
  if (selected && request) void inspect(selected, request);
});
dialog.addEventListener("cancel", (event) => {
  event.preventDefault();
  if (!sent) close();
});
window.addEventListener("pagehide", close);
window.addEventListener("popstate", close);
document.addEventListener("visibilitychange", () => {
  if (document.hidden && dialog.open) close();
});
const root = document.getElementById("children-app");
if (root)
  new MutationObserver(() => {
    if (
      dialog.open &&
      selected &&
      !sent &&
      !root.querySelector(`button[data-child-mode="${CSS.escape(selected)}"]:enabled`)
    )
      close();
  }).observe(root, { childList: true, subtree: true });
