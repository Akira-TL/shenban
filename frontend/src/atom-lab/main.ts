import "@fontsource-variable/noto-sans-sc";
import "../devices/styles.css";
import "./style.css";
import { AccountError, restoreSession } from "../account/api.ts";
import { LabError, requestState, type Action } from "./api.ts";
import { actionLabels, buttons, canSend, render, retry, type Screen } from "./view.ts";

interface Request {
  readonly controller: AbortController;
  readonly action: Action | null;
}

let screen: Screen = { phase: "checking" };
let csrfToken: string | null = null;
let active: Request | null = null;
let timer: number | undefined;
let notice = "";

function cancelRequest(): void {
  window.clearTimeout(timer);
  active?.controller.abort();
  active = null;
}

async function perform(action: Action | null = null): Promise<void> {
  if (document.hidden || screen.phase === "signedOut" || active?.action) return;
  if (action === null) {
    if (active) return;
  } else {
    if (screen.phase !== "ready" || !csrfToken || !canSend(action, screen.state)) return;
    cancelRequest();
    notice = "";
  }

  window.clearTimeout(timer);
  const controller = new AbortController();
  const request = { controller, action };
  active = request;
  const timeout = window.setTimeout(() => controller.abort(), 10_000);
  let delay = 1_500;
  if (action !== null) render(screen, action, notice);
  try {
    const token = csrfToken ?? (await restoreSession(controller.signal)).meta.csrfToken;
    if (active !== request) return;
    csrfToken = token;
    const state = await requestState(
      controller.signal,
      action ? { action, csrfToken: token } : undefined,
    );
    if (active === request) screen = { phase: "ready", state };
  } catch (error) {
    if (active !== request) return;
    const status = error instanceof AccountError || error instanceof LabError ? error.status : 0;
    if (status === 401) {
      csrfToken = null;
      notice = "";
      screen = { phase: "signedOut" };
    } else if (action !== null) {
      if (status === 403) csrfToken = null;
      notice = `${actionLabels[action]}请求结果未确认，请核对当前任务。`;
      screen = { phase: "checking" };
      delay = 0;
    } else {
      const message = status === 403 ? "当前账号未获准使用合成联测。" : "暂时无法读取设备状态。";
      screen = { phase: "error", message };
      delay = 5_000;
    }
  } finally {
    window.clearTimeout(timeout);
    if (active === request) {
      active = null;
      render(screen, null, notice);
      if (!document.hidden && screen.phase !== "signedOut") {
        timer = window.setTimeout(() => void perform(), delay);
      }
    }
  }
}

for (const action of ["play", "record", "stop"] as const) {
  buttons[action].addEventListener("click", () => void perform(action));
}
retry.addEventListener("click", () => void perform());

function reset(): void {
  cancelRequest();
  screen = { phase: "checking" };
  csrfToken = null;
  notice = "";
  render(screen, null, notice);
}

document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    window.clearTimeout(timer);
  } else if (!active?.action) {
    reset();
    void perform();
  }
});
window.addEventListener("pagehide", reset);
window.addEventListener("pageshow", (event) => {
  if (event.persisted) void perform();
});

void perform();
