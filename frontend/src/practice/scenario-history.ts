import { control } from "../training-delivery/page.ts";
import { readScenarioHistory } from "./api/sessions.ts";
import { boundChild, practiceError, type ChildBinding } from "./api/transport.ts";
import { completionHref, practiceHref } from "./routes.ts";

const history = control("scenario-history", HTMLDetailsElement);
const list = control("scenario-history-list", HTMLUListElement);
const message = control("scenario-history-message", HTMLParagraphElement);
const more = control("scenario-history-more", HTMLButtonElement);

export function clearScenarioHistory(): void {
  history.hidden = true;
  history.open = false;
  list.replaceChildren();
  message.textContent = "";
  more.hidden = true;
  more.disabled = false;
}

export function connectScenarioHistory(
  child: ChildBinding,
  signal: AbortSignal,
  recover: (error: unknown) => boolean,
): void {
  let after: string | null = null;
  let loaded = false;
  history.hidden = false;
  async function append(): Promise<void> {
    if (more.disabled) return;
    more.disabled = true;
    message.textContent = "正在核对练习记录…";
    try {
      const page = await readScenarioHistory(child.childId, after, signal);
      await boundChild(signal, child);
      for (const { session, title } of page.data) {
        const row = document.createElement("li");
        row.className = "delivery-card";
        const titleLabel = document.createElement("span");
        titleLabel.textContent = title ?? "课程版本暂不可用";
        const finished = session.status === "completed";
        row.append(titleLabel);
        if (finished || title !== null) {
          const action = document.createElement("a");
          action.className = "delivery-button";
          action.textContent = finished ? "查看总结" : "继续练习";
          action.href = finished
            ? completionHref(session.trainingSessionId)
            : practiceHref("scenarios", session);
          row.append(action);
        }
        list.append(row);
      }
      after = page.cursor;
      loaded = true;
      message.textContent = list.childElementCount ? "" : "还没有情景练习记录。";
      more.textContent = "加载更多记录";
      more.hidden = after === null;
    } catch (error) {
      if (!signal.aborted && !recover(error)) {
        message.textContent = practiceError(error);
        more.textContent = "重试读取";
        more.hidden = false;
      }
    } finally {
      if (!signal.aborted) more.disabled = false;
    }
  }
  history.addEventListener(
    "toggle",
    () => {
      if (history.open && !loaded) void append();
    },
    { signal },
  );
  more.addEventListener("click", () => void append(), { signal });
}
