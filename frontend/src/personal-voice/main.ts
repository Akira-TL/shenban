import { watchOfflineInvalidation } from "../child-context/offline-access.ts";
import { parseChildSelection } from "../child-context/selection.ts";
import { readWorkspace, VoiceError } from "./api.ts";
import { WorkspaceError } from "../child-workspace/session.ts";
import { renderCapture } from "./capture.ts";
import { renderIntro } from "./intro.ts";
import { renderReview } from "./review.ts";
import { renderSelection } from "./selection.ts";
import { anchor, message, node, paths, uid, VoiceAudio } from "./ui.ts";
import type { Page, PageName } from "./ui.ts";
import "@fontsource-variable/noto-sans-sc";
import "./style.css";

const render = {
  intro: renderIntro,
  capture: renderCapture,
  review: renderReview,
  selection: renderSelection,
};
const queries = {
  data: document.querySelector("#voice-data"),
  status: document.querySelector("#voice-status"),
  child: document.querySelector("#voice-child"),
  back: document.querySelector("#voice-back"),
};

async function start(): Promise<void> {
  const name = document.body.dataset.page;
  const { data, status, child, back } = queries;
  if (
    !name ||
    !Object.hasOwn(paths, name) ||
    !(data instanceof HTMLElement) ||
    !(status instanceof HTMLElement) ||
    !(child instanceof HTMLElement) ||
    !(back instanceof HTMLAnchorElement)
  )
    return;
  const pageName = name as PageName;
  const lifetime = new AbortController();
  const signal = lifetime.signal;
  const audio = new VoiceAudio();
  const listeners = new Set<() => void>();
  let pending = false;
  let inactive = false;
  let expiry: ReturnType<typeof setTimeout> | undefined;
  const interrupt = () => {
    audio.stop();
    for (const stop of listeners) stop();
  };
  const stop = () => {
    if (inactive) return;
    inactive = true;
    lifetime.abort();
    clearTimeout(expiry);
    interrupt();
  };
  const locked = (text: string) => {
    stop();
    status.textContent = text;
    child.textContent = "";
    data.replaceChildren(anchor("重新核对会话", location.pathname + location.search));
    back.href = "/companion";
  };
  window.addEventListener("pagehide", stop, { once: true });
  window.addEventListener("pageshow", (event) => {
    if (event.persisted) location.reload();
  });
  document.addEventListener(
    "visibilitychange",
    () => {
      if (document.hidden) interrupt();
    },
    { signal },
  );

  try {
    const query = new URLSearchParams(location.search);
    const explicit = uid(query, "childId");
    const collectionId = uid(query, "collectionId");
    const itemId = uid(query, "itemId");
    const sampleId = uid(query, "sampleId");
    const workspace = await readWorkspace(explicit, signal);
    signal.throwIfAborted();
    if (!workspace) {
      status.textContent = "请先选择儿童，再打开个人声线。";
      data.append(anchor("打开孩子管理", "/children", true));
      return;
    }
    const source = query.getAll("source");
    const cameFromExpression = source.length === 1 && source[0] === "C01";
    const common = { childId: workspace.childId, source: cameFromExpression ? "C01" : "F01" };
    const originParams = new URLSearchParams({ childId: workspace.childId });
    const origin = cameFromExpression ? `/?${originParams}` : `/companion?${originParams}`;
    const link: Page["link"] = (page, ids) => {
      const parameters = new URLSearchParams(common);
      if (ids?.collectionId) parameters.set("collectionId", ids.collectionId);
      if (ids?.itemId) parameters.set("itemId", ids.itemId);
      if (ids?.sampleId) parameters.set("sampleId", ids.sampleId);
      return `${paths[page]}?${parameters}`;
    };
    child.textContent = workspace.nickname;
    back.href =
      pageName === "intro" || pageName === "selection"
        ? origin
        : pageName === "review" && collectionId
          ? link("capture", { collectionId, itemId: itemId ?? undefined })
          : link("intro");
    watchOfflineInvalidation((id) => {
      if (inactive || (id !== null && id.toLowerCase() !== workspace.childId.toLowerCase())) return;
      locked("会话或个人声线合成用途已变化，请重新核对。");
      back.href = origin;
      data.append(anchor("打开声音选择", link("selection")));
    }, "voice_synthesis");
    if (typeof BroadcastChannel !== "undefined") {
      const channel = new BroadcastChannel("shenban.child-context");
      channel.onmessage = (event: MessageEvent<unknown>) => {
        const selection = parseChildSelection(event.data);
        if (selection && selection.childId?.toLowerCase() !== workspace.childId.toLowerCase())
          locked("儿童已切换，请从当前儿童的入口重新打开。");
      };
      signal.addEventListener("abort", () => channel.close(), { once: true });
    }
    const time =
      Date.parse(workspace.session.sessionExpiresAt) - Date.parse(workspace.session.serverTime);
    if (time <= 0) {
      locked("会话已到期，请重新登录。");
      return;
    }
    expiry = setTimeout(() => locked("会话已到期，请重新登录。"), time);
    window.addEventListener(
      "focus",
      () => {
        void readWorkspace(workspace.childId, signal)
          .then((current) => {
            if (!inactive && current?.session.sessionId !== workspace.session.sessionId)
              locked("会话已变化，请从当前儿童的入口重新打开。");
          })
          .catch((error: unknown) => {
            if (
              !inactive &&
              (error instanceof VoiceError || error instanceof WorkspaceError) &&
              [401, 403, 404].includes(error.status)
            ) {
              locked(message(error));
            }
          });
      },
      { signal },
    );
    const page: Page = {
      name: pageName,
      workspace,
      data,
      status,
      signal,
      audio,
      link,
      origin,
      collectionId,
      itemId,
      sampleId,
      onInterrupt: (callback) => listeners.add(callback),
      run: async (action, control) => {
        if (inactive || pending) return;
        pending = true;
        if (control) control.disabled = true;
        data.setAttribute("aria-busy", "true");
        status.textContent = "";
        try {
          await action();
        } catch (error) {
          if (!inactive) status.textContent = message(error);
        } finally {
          pending = false;
          if (control) control.disabled = false;
          if (!inactive) data.removeAttribute("aria-busy");
        }
      },
    };
    status.textContent = "";
    await render[pageName](page);
  } catch (error) {
    if (inactive) return;
    const problem = message(error);
    data.replaceChildren(
      anchor("重新读取", location.pathname + location.search),
      anchor("打开账号", "/account"),
      anchor("返回对话", "/"),
    );
    status.textContent = problem;
    const spacer = node("p", "如会话已到期，可重新登录后从儿童工作区进入。");
    data.prepend(spacer);
  }
}

void start();
