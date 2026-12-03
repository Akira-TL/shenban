import { isUuid, sameId } from "../../grants/api/primitives.ts";
import { isForbidden, trainingReward } from "../../rewards/api.ts";
import { reloadablePage, sessionLifetime } from "../../training-delivery/page.ts";
import { readPracticeContent } from "../api/catalog.ts";
import { matchesSession, readAttempts, readSession } from "../api/sessions.ts";
import type { TrainingSession } from "../api/sessions.ts";
import { accessDenied, boundChild, PracticeError, practiceError } from "../api/transport.ts";
import type { ChildBinding } from "../api/transport.ts";
import { practiceHref, practicePath } from "../routes.ts";
import { ui } from "../view.ts";
import { completionCommand, readCompletion, sendCompletion } from "./api.ts";
import type { CompletionReceipt, CompletionScope } from "./api.ts";
import { clearPending, keepPending, readPending } from "./pending.ts";
import type { PendingCompletion } from "./pending.ts";
import { CompletionView } from "./view.ts";
import type { ResumePractice } from "./view.ts";
import "./style.css";

type BoundChild = Awaited<ReturnType<typeof boundChild>>;

async function resumePractice(
  session: TrainingSession,
  child: BoundChild,
  signal: AbortSignal,
): Promise<ResumePractice | null> {
  const content = await readPracticeContent(session.contentVersionId, signal).catch(
    (error: unknown) => {
      if (accessDenied(error) || signal.aborted) throw error;
      return null;
    },
  );
  if (!content || content.dataOrigin !== child.dataOrigin) return null;
  const sources = new URLSearchParams(location.search).getAll("itemId");
  const [source] = sources;
  const item =
    sources.length === 1 && isUuid(source)
      ? content.items.find((entry) => sameId(entry.itemId, source))
      : null;
  return {
    href: practiceHref(content.kind, { ...session, itemId: item?.itemId }),
    label: item ? "回到本题" : "继续练习",
  };
}

function finalRejection(error: unknown): error is PracticeError {
  return (
    error instanceof PracticeError &&
    error.status >= 400 &&
    error.status < 500 &&
    ![408, 425, 429].includes(error.status)
  );
}

export function mountCompletion(): void {
  const view = new CompletionView();
  let expectedChild: ChildBinding | undefined;
  let currentScope: CompletionScope | null = null;
  let refreshOnReconnect = true;
  ui.title.textContent = "训练总结";
  document.title = "训练总结 · 声伴";

  function reset(): void {
    view.reset();
    ui.status.hidden = false;
    ui.message.textContent = "正在核对本次训练…";
    ui.reload.hidden = ui.activate.hidden = true;
    refreshOnReconnect = true;
  }

  function fail(error: unknown): void {
    const denied = accessDenied(error);
    const invalid = error instanceof PracticeError && [400, 404, 410].includes(error.status);
    if (currentScope) {
      if (denied || invalid) {
        clearPending(currentScope);
        currentScope = null;
      } else {
        const pending = readPending(currentScope);
        if (pending) {
          showPending(pending);
          return;
        }
      }
    }
    reset();
    ui.message.textContent = practiceError(error);
    ui.reload.hidden = denied || invalid;
    ui.activate.hidden = !denied;
    refreshOnReconnect = !ui.reload.hidden;
  }

  async function loadRecap(receipt: CompletionReceipt, child: ChildBinding, signal: AbortSignal) {
    const [content, attempts] = await Promise.all([
      readPracticeContent(receipt.contentVersionId, signal),
      readAttempts(receipt, signal),
    ]);
    const current = await boundChild(signal, child);
    if (signal.aborted || content.dataOrigin !== current.dataOrigin) return;
    if (content.kind === "scenarios") view.returnToScenarios(practicePath("scenarios"));
    if (content.kind === "finals") view.showNextTraining(practicePath("syllables"), "继续练音节");
    const practiced = new Set(
      attempts
        .filter((attempt) => attempt.status === "valid" || attempt.status === "unscored")
        .map((attempt) => attempt.itemId.toLowerCase()),
    );
    const skipped = new Set(
      attempts
        .filter((attempt) => attempt.status === "skipped")
        .map((attempt) => attempt.itemId.toLowerCase()),
    );
    const tried = content.items.filter((item) => practiced.has(item.itemId.toLowerCase()));
    const review = content.items.filter(
      (item) => skipped.has(item.itemId.toLowerCase()) && !practiced.has(item.itemId.toLowerCase()),
    );
    view.showRecap(
      content.title,
      tried.map((item) => item.text),
      review.map((item) => item.text),
    );
  }

  function showReceipt(
    receipt: CompletionReceipt,
    child: ChildBinding,
    celebrate: boolean,
    signal: AbortSignal,
  ): void {
    clearPending({ ...receipt, sessionId: child.sessionId });
    currentScope = null;
    refreshOnReconnect = false;
    view.showReceipt(receipt, celebrate);
    void boundChild(signal, child)
      .then((scope) =>
        trainingReward({ ...scope, csrf: scope.meta.csrfToken, signal }, receipt.completionEventId),
      )
      .then((reward) => {
        if (!signal.aborted) view.showReward(reward);
      })
      .catch((error: unknown) => {
        if (signal.aborted) return;
        if (accessDenied(error) || isForbidden(error)) {
          fail(new PracticeError("当前儿童无法读取这次训练的奖励。", 403));
          return;
        }
        view.showReward();
      });
    void loadRecap(receipt, child, signal).catch((error: unknown) => {
      if (!signal.aborted && accessDenied(error)) fail(error);
    });
  }

  function showPending(pending: PendingCompletion): void {
    refreshOnReconnect = true;
    const detail = pending.saved
      ? "完成请求已保存在此浏览器标签页。联网后会先核对儿童模式，再同步训练。"
      : "请保持此页打开，联网后重试。离开或刷新会丢失本次完成请求。";
    view.show("训练记录待同步", detail, { check: "查看同步状态" });
  }

  async function load(pageSignal: AbortSignal): Promise<void> {
    let signal = pageSignal;
    try {
      const values = new URLSearchParams(location.search).getAll("trainingSessionId");
      const [id] = values;
      if (values.length !== 1 || !isUuid(id))
        throw new PracticeError("训练链接不完整，请从训练中心重新进入。", 400);

      const child = await boundChild(signal, expectedChild);
      expectedChild = { childId: child.childId, sessionId: child.sessionId };
      signal = sessionLifetime(child.meta, pageSignal, () =>
        fail(new PracticeError("儿童模式已到期，请重新进入。", 401)),
      );
      const existing = await readCompletion(id, child, signal);
      if (existing) {
        showReceipt(existing, child, false, signal);
        return;
      }

      const snapshot = await readSession(id, signal);
      const session = snapshot.data;
      if (!sameId(session.childId, child.childId))
        throw new PracticeError("这次训练不属于当前儿童。", 403);
      const scope: CompletionScope = { ...session, sessionId: child.sessionId };
      if (session.status === "completed") {
        const latest = await readCompletion(id, child, signal);
        if (!latest || !matchesSession(latest, session))
          throw new PracticeError("暂时无法核对训练完成回执，请重试。");
        showReceipt(latest, child, false, signal);
        return;
      }
      if (session.status === "cancelled") {
        clearPending(scope);
        throw new PracticeError("这次训练已取消，请返回训练中心。", 410);
      }

      const resume = await resumePractice(session, child, signal);
      await boundChild(signal, child);
      currentScope = scope;
      let sending = false;
      async function sync(pending: PendingCompletion, confirmedNow: boolean): Promise<void> {
        if (sending || signal.aborted) return;
        sending = true;
        refreshOnReconnect = true;
        view.show("正在同步训练记录", "正在核对并保存这次训练。", { resume });
        if (confirmedNow) view.focus();
        try {
          const receipt = await sendCompletion(scope, pending.command, signal);
          showReceipt(receipt, child, true, signal);
          view.focus();
        } catch (error: unknown) {
          if (signal.aborted) return;
          if (accessDenied(error)) {
            fail(error);
          } else if (finalRejection(error)) {
            clearPending(scope);
            refreshOnReconnect = false;
            if (error.status === 409 && error.code === "TRAINING_INCOMPLETE") {
              view.show("还有练习需要完成", "已提交的练习记录会保留。你可以回去继续练习。", {
                resume,
              });
            } else {
              view.show("这次训练暂未完成", error.message, { check: "重新核对训练", resume });
            }
            view.focus();
          } else {
            showPending(pending);
            if (confirmedNow) view.focus();
          }
        } finally {
          sending = false;
        }
      }

      const pending = readPending(scope);
      if (pending) {
        await sync(pending, false);
        return;
      }
      refreshOnReconnect = false;
      view.show("要完成这次训练吗？", "确认后会核对练习记录，并保存本次训练。", {
        confirm: true,
        resume,
      });
      view.confirm.addEventListener(
        "click",
        () => {
          if (sending || signal.aborted) return;
          try {
            const entry = keepPending(scope, completionCommand(snapshot));
            void sync(entry, true);
          } catch (error: unknown) {
            view.show("暂时无法提交训练", practiceError(error), {
              check: "重新核对训练",
              resume,
            });
            view.focus();
          }
        },
        { once: true, signal },
      );
    } catch (error: unknown) {
      if (!signal.aborted) fail(error);
    }
  }

  const reload = reloadablePage(reset, load);
  ui.reload.addEventListener("click", reload);
  view.check.addEventListener("click", reload);
  window.addEventListener("online", () => {
    if (refreshOnReconnect && !document.hidden) reload();
  });
  reload();
}
