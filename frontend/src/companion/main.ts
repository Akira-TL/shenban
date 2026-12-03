import { parseChildSelection } from "../child-context/selection.ts";
import { readChildMode } from "../child-workspace/session.ts";
import { isUuid } from "../grants/api/primitives.ts";
import { isDay } from "../plans/contracts.ts";
import { accessDenied, boundChild } from "../practice/api/transport.ts";
import { readTasks } from "../training-delivery/api.ts";
import { isAccessError, reloadablePage, sessionLifetime } from "../training-delivery/page.ts";
import { readTrainingHistory } from "./api.ts";
import { companionPath, matchesCompanionChild } from "./routes.ts";
import { refresh, showChild, showGate, showHistory, showTasks } from "./view.ts";

function localDay(serverTime: string, timeZone: string): string {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(new Date(serverTime));
  const day = ["year", "month", "day"].map(
    (type) => parts.find((part) => part.type === type)?.value,
  );
  const date = day.join("-");
  if (!isDay(date)) throw new Error("无法核对家庭日期。");
  return date;
}

function denied(): void {
  showGate("请家长在孩子管理中开启当前孩子的儿童模式，再查看伙伴页。", true);
}

async function readAvailable<T>(
  request: Promise<T>,
  accessError: (error: unknown) => boolean,
): Promise<T | null> {
  try {
    return await request;
  } catch (error: unknown) {
    if (accessError(error)) throw error;
    return null;
  }
}

async function load(pageSignal: AbortSignal): Promise<void> {
  let search = location.search;
  let signal = pageSignal;
  const current = () => !signal.aborted && !document.hidden && location.search === search;
  refresh.disabled = true;
  try {
    const { data, meta } = await readChildMode(
      AbortSignal.any([pageSignal, AbortSignal.timeout(15000)]),
    );
    if (!current()) return;
    if (!data || !matchesCompanionChild(search, data.childId)) {
      denied();
      return;
    }
    const { childId } = data;
    if (!new URLSearchParams(search).has("childId")) {
      history.replaceState(history.state, "", companionPath(childId) + location.hash);
      search = location.search;
    }
    signal = sessionLifetime(meta, pageSignal, denied);
    showChild(data);
    const day = localDay(meta.serverTime, data.timezone);
    const [snapshot, requestedTasks] = await Promise.all([
      readAvailable(readTrainingHistory(childId, signal), accessDenied),
      readAvailable(readTasks(childId, day, signal), isAccessError),
    ]);
    if (!current()) return;
    const date = snapshot?.localDate ?? day;
    const tasks =
      date === day
        ? requestedTasks
        : await readAvailable(readTasks(childId, date, signal), isAccessError);
    if (!current()) return;
    await boundChild(signal, { childId, sessionId: meta.sessionId });
    if (!current()) return;
    showTasks(date, tasks);
    showHistory(snapshot);
  } catch (error: unknown) {
    if (!current()) return;
    if (isAccessError(error) || accessDenied(error)) denied();
    else showGate("暂时无法核对儿童模式，请刷新重试。");
  } finally {
    if (current()) refresh.disabled = false;
  }
}

const reload = reloadablePage(showGate, load);
refresh.addEventListener("click", reload);
window.addEventListener("popstate", reload);

try {
  const channel = new BroadcastChannel("shenban.child-context");
  channel.addEventListener("message", (event: MessageEvent<unknown>) => {
    const selection = parseChildSelection(event.data);
    if (event.origin !== location.origin || !selection) return;
    const path = isUuid(selection.childId)
      ? companionPath(selection.childId)
      : "/companion?context=children";
    history.replaceState(null, "", path);
    reload();
  });
  window.addEventListener("pagehide", (event) => {
    if (!event.persisted) channel.close();
  });
} catch {}

reload();
