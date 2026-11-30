import { AccountError, login, logout, restoreSession } from "./api.ts";
import type { AccountAction } from "./api.ts";
import type { AccountState, IdentityResponse, Notice } from "./contracts.ts";
import { controls, renderAccount } from "./view.ts";

let state: AccountState = { phase: "restoring", notice: null };
let pending: AbortController | null = null;
let operation = 0;
let expiryTimer: number | undefined;
let retryTimer: number | undefined;
let deadline = 0;

function clearExpiry(): void {
  window.clearTimeout(expiryTimer);
  expiryTimer = undefined;
  deadline = 0;
}

function update(next: AccountState, focus = false): void {
  state = next;
  renderAccount(state, focus);
  window.clearTimeout(retryTimer);
  const retryAt = state.notice?.retryAt;
  if (retryAt && retryAt > Date.now()) {
    retryTimer = window.setTimeout(
      () => update(state),
      Math.min(retryAt - Date.now(), 2_147_483_647),
    );
  }
}

function info(message: string, tone: Notice["tone"] = "info"): Notice {
  return { tone, message, requestId: null, credentialError: false, retryAt: null };
}

function expire(): void {
  if (deadline > Date.now()) {
    expiryTimer = window.setTimeout(expire, Math.min(deadline - Date.now(), 2_147_483_647));
    return;
  }
  operation += 1;
  pending?.abort();
  pending = null;
  clearExpiry();
  controls.credential.value = "";
  update({ phase: "signedOut", notice: info("当前会话已到期，请重新登录。") });
}

function acceptSession(session: IdentityResponse, focus: boolean): void {
  const remaining = Date.parse(session.meta.sessionExpiresAt) - Date.parse(session.meta.serverTime);
  if (remaining <= 0) throw new AccountError("当前会话已到期，请重新登录。", 401);
  clearExpiry();
  deadline = Date.now() + remaining;
  expiryTimer = window.setTimeout(expire, Math.min(remaining, 2_147_483_647));
  controls.credential.value = "";
  update({ phase: "signedIn", session, notice: null }, focus);
}

function failure(
  error: unknown,
  action: AccountAction,
  previous: AccountState,
  focus: boolean,
): void {
  clearExpiry();
  const failure =
    error instanceof AccountError
      ? error
      : new AccountError("这次操作未完成，请重新读取账号后再试。", 0);
  const notice: Notice = {
    tone: "error",
    message: failure.message,
    requestId: failure.requestId,
    credentialError: failure.credentialError,
    retryAt: failure.retryAt,
  };
  if (failure.status === 401) {
    if (action !== "login" && "session" in previous) controls.credential.value = "";
    const initial =
      action === "restore" && (previous.phase === "restoring" || previous.phase === "signedOut");
    update({ phase: "signedOut", notice: initial ? null : notice }, focus && !initial);
    return;
  }
  if (action === "login" && failure.status >= 400 && failure.status < 500) {
    update({ phase: "signedOut", notice }, focus);
    return;
  }
  const uncertain = action === "logout" ? "未能确认退出结果，请重新读取账号，核对会话状态。" : null;
  update(
    { phase: "unavailable", notice: { ...notice, message: uncertain ?? notice.message } },
    focus,
  );
}

async function perform(action: AccountAction, credential = "", focus = false): Promise<void> {
  if (pending || (state.notice?.retryAt && state.notice.retryAt > Date.now())) return;
  const previous = state;
  const session = "session" in state ? state.session : null;
  if (action === "logout" && !session) return;
  if (action === "login" && state.phase !== "signedOut") return;
  clearExpiry();
  if (action === "login") update({ phase: "signingIn", notice: null });
  else if (session)
    update({ phase: action === "logout" ? "signingOut" : "refreshing", session, notice: null });
  else update({ phase: "restoring", notice: null });

  const current = ++operation;
  const controller = new AbortController();
  pending = controller;
  const timeout = window.setTimeout(() => controller.abort(), 15_000);
  try {
    if (action === "logout" && session) {
      await logout(session.meta, controller.signal);
      if (current !== operation) return;
      controls.credential.value = "";
      update({ phase: "signedOut", notice: info("已退出登录。", "success") }, focus);
    } else {
      const response =
        action === "login"
          ? await login(credential, controller.signal)
          : await restoreSession(controller.signal);
      if (current !== operation) return;
      acceptSession(response, focus);
    }
  } catch (error) {
    if (current === operation) failure(error, action, previous, focus);
  } finally {
    window.clearTimeout(timeout);
    if (current === operation) pending = null;
  }
}

controls.form.addEventListener("submit", (event) => {
  event.preventDefault();
  if (pending || state.phase !== "signedOut") return;
  const credential = controls.credential.value.trim();
  if (!credential) {
    update({
      phase: "signedOut",
      notice: { ...info("请输入一次性登录凭证。", "error"), credentialError: true },
    });
    controls.credential.focus();
    return;
  }
  void perform("login", credential, true);
});

controls.retry.addEventListener("click", () => void perform("restore", "", true));
controls.refresh.addEventListener("click", () => void perform("restore", "", true));
controls.logout.addEventListener("click", () => void perform("logout", "", true));

window.addEventListener("pagehide", () => {
  operation += 1;
  pending?.abort();
  pending = null;
  clearExpiry();
  window.clearTimeout(retryTimer);
  controls.credential.value = "";
  update({ phase: "restoring", notice: null });
});

window.addEventListener("pageshow", (event) => {
  if (event.persisted) void perform("restore");
});

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") void perform("restore");
});

renderAccount(state);
void perform("restore");
