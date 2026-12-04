import { parseChildSelection } from "../child-context/selection.ts";
import { readChildMode, WorkspaceError } from "../child-workspace/session.ts";
import { isUuid, sameId } from "../grants/api/primitives.ts";
import { boundChild } from "../practice/api/transport.ts";
import { reloadablePage, sessionLifetime } from "../training-delivery/page.ts";
import { isForbidden, snapshot, type RewardScope } from "./api.ts";
import { clearLocal } from "./draft.ts";

export const paths = {
  companion: "/companion",
  outfit: "/companion/outfit",
  shop: "/companion/shop",
  preview: "/companion/preview",
  badges: "/companion/badges",
  badge: "/companion/badges/detail",
};
export type RewardPage = keyof typeof paths;
export type RewardSnapshot = Awaited<ReturnType<typeof snapshot>>;

export function rewardPath(
  page: RewardPage,
  childId: string,
  selections: Record<string, string> = {},
): string {
  return `${paths[page]}?${new URLSearchParams({ ...selections, childId })}`;
}

function matches(childId: string): boolean {
  const search = new URLSearchParams(location.search);
  const ids = search.getAll("childId");
  const first = ids[0];
  return (
    !search.has("context") &&
    (ids.length === 0 || (ids.length === 1 && first !== undefined && sameId(first, childId)))
  );
}

export function startRewardPage(
  page: RewardPage,
  reset: () => void,
  load: (scope: RewardScope, result: RewardSnapshot, refresh: () => void) => void,
  fail: (error: unknown) => void,
): () => void {
  const reload = reloadablePage(reset, async (pageSignal) => {
    let activeSignal = pageSignal;
    try {
      const { data, meta } = await readChildMode(
        AbortSignal.any([pageSignal, AbortSignal.timeout(15000)]),
      );
      pageSignal.throwIfAborted();
      if (!data || !matches(data.childId)) {
        throw new WorkspaceError("当前儿童模式不能访问这个页面，请家长重新核对。", 403);
      }
      const signal = sessionLifetime(meta, pageSignal, () =>
        restricted(new WorkspaceError("儿童模式已过期，请家长重新开启。", 401)),
      );
      activeSignal = signal;
      const scope = {
        childId: data.childId,
        sessionId: meta.sessionId,
        csrf: meta.csrfToken,
        signal,
      };
      const result = await snapshot(scope, undefined, true);
      await boundChild(signal, scope);
      signal.throwIfAborted();
      if (!matches(scope.childId)) throw new WorkspaceError("儿童模式已切换。", 403);
      load(scope, result, reload);
    } catch (error: unknown) {
      if (activeSignal.aborted) return;
      if (isForbidden(error)) restricted(error);
      else fail(error);
    }
  });

  function restricted(error: unknown): void {
    clearLocal();
    reset();
    fail(error);
  }

  window.addEventListener("popstate", reload);
  try {
    const channel = new BroadcastChannel("shenban.child-context");
    channel.addEventListener("message", (event: MessageEvent<unknown>) => {
      const selection = parseChildSelection(event.data);
      if (event.origin !== location.origin || !selection) return;
      clearLocal();
      if (page !== "companion") {
        const child = selection.childId;
        const next =
          child && isUuid(child) ? rewardPath(page, child) : `${paths[page]}?context=children`;
        history.replaceState(null, "", next);
      }
      reload();
    });
    window.addEventListener("pagehide", (event) => {
      if (!event.persisted) channel.close();
    });
  } catch {}
  reload();
  return reload;
}
