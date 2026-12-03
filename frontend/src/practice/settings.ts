import { ChildrenError, readTrainingLimit } from "../children/api.ts";
import { isTrainingMinutes } from "../children/contracts.ts";
import { object } from "../plans/contracts.ts";
import { sameId } from "../grants/api/primitives.ts";
import { control } from "../training-delivery/page.ts";
import { accessDenied, boundChild, type ChildBinding } from "./api/transport.ts";
import "./settings.css";

const storageKey = "shenban.practice.preferences";

export interface TrainingPreferences {
  readonly minutes: number;
  readonly volume: "normal" | "gentle";
  readonly remind: boolean;
}

function preferences(value: unknown): value is TrainingPreferences {
  return (
    object(value) &&
    isTrainingMinutes(value.minutes) &&
    (value.volume === "normal" || value.volume === "gentle") &&
    typeof value.remind === "boolean"
  );
}

export function currentPreferences(child: ChildBinding): TrainingPreferences | null {
  try {
    const raw: unknown = JSON.parse(sessionStorage.getItem(storageKey) ?? "null");
    if (
      object(raw) &&
      typeof raw.childId === "string" &&
      typeof raw.sessionId === "string" &&
      sameId(raw.childId, child.childId) &&
      sameId(raw.sessionId, child.sessionId) &&
      preferences(raw.value)
    )
      return raw.value;
  } catch {
    return null;
  }
  return null;
}

export function audioVolume(child: ChildBinding): number {
  return currentPreferences(child)?.volume === "gentle" ? 0.55 : 1;
}

export function bindTrainingSettings(child: ChildBinding, signal: AbortSignal): void {
  if (signal.aborted) return;
  const settings = control("training-settings", HTMLButtonElement);
  const dialog = control("training-options", HTMLDialogElement);
  const form = control("training-options-form", HTMLFormElement);
  const duration = control("training-options-duration", HTMLInputElement);
  const volume = control("training-options-volume", HTMLSelectElement);
  const reminder = control("training-options-reminder", HTMLInputElement);
  const cancel = control("training-options-cancel", HTMLButtonElement);
  const note = control("training-options-note", HTMLParagraphElement);
  const saved = control("training-options-saved", HTMLParagraphElement);
  const limit = control("training-options-limit", HTMLParagraphElement);
  const retryLimit = control("training-options-limit-retry", HTMLButtonElement);
  const listeners = { signal };
  let limitRequest: AbortController | null = null;

  function close(): void {
    limitRequest?.abort();
    limitRequest = null;
    if (dialog.open) dialog.close();
    limit.textContent = "";
    retryLimit.hidden = true;
  }

  async function loadLimit(): Promise<void> {
    limitRequest?.abort();
    const operation = new AbortController();
    limitRequest = operation;
    const readSignal = AbortSignal.any([signal, operation.signal]);
    limit.textContent = "正在读取监护时限…";
    retryLimit.hidden = true;
    try {
      const policy = await readTrainingLimit(child.childId, readSignal);
      await boundChild(readSignal, child);
      if (readSignal.aborted || !dialog.open) return;
      limit.textContent =
        policy.maxMinutes === null
          ? "监护人未设置单次训练时限。"
          : `监护人设置每次最多练习 ${policy.maxMinutes} 分钟。`;
    } catch (error: unknown) {
      if (readSignal.aborted || !dialog.open) return;
      const denied =
        accessDenied(error) ||
        (error instanceof ChildrenError && [401, 403, 404, 410].includes(error.status));
      limit.textContent = denied
        ? "暂时无法查看时限，请重新核对当前儿童模式。"
        : "暂时无法读取监护时限，请检查网络后重试。";
      retryLimit.hidden = denied;
    } finally {
      if (limitRequest === operation) limitRequest = null;
    }
  }

  settings.hidden = false;
  settings.addEventListener(
    "click",
    () => {
      const current = currentPreferences(child);
      duration.value = String(current?.minutes ?? 5);
      volume.value = current?.volume ?? "normal";
      reminder.checked = current?.remind ?? true;
      note.textContent = "";
      dialog.showModal();
      void loadLimit();
    },
    listeners,
  );
  cancel.addEventListener("click", close, listeners);
  dialog.addEventListener(
    "cancel",
    (event) => {
      event.preventDefault();
      close();
    },
    listeners,
  );
  retryLimit.addEventListener(
    "click",
    () => {
      limit.focus();
      void loadLimit();
    },
    listeners,
  );
  form.addEventListener(
    "submit",
    (event) => {
      event.preventDefault();
      const value = {
        minutes: duration.valueAsNumber,
        volume: volume.value,
        remind: reminder.checked,
      };
      if (!preferences(value)) {
        note.textContent = "请选择 1 至 60 分钟，并确认示范音设置。";
        duration.focus();
        return;
      }
      try {
        sessionStorage.setItem(
          storageKey,
          JSON.stringify({ childId: child.childId, sessionId: child.sessionId, value }),
        );
        saved.textContent = "本次训练设置已保存。";
        close();
      } catch {
        note.textContent = "浏览器暂时无法保存本次设置，请重试。";
      }
    },
    listeners,
  );
  signal.addEventListener(
    "abort",
    () => {
      close();
      settings.hidden = true;
      saved.textContent = "";
    },
    { once: true },
  );
}
