import { object } from "../plans/contracts.ts";
import { sameId } from "../grants/api/primitives.ts";
import { control } from "../training-delivery/page.ts";
import type { ChildBinding } from "./api/transport.ts";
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
    typeof value.minutes === "number" &&
    Number.isSafeInteger(value.minutes) &&
    value.minutes >= 1 &&
    value.minutes <= 60 &&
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
  const settings = control("training-settings", HTMLButtonElement);
  const dialog = control("training-options", HTMLDialogElement);
  const form = control("training-options-form", HTMLFormElement);
  const duration = control("training-options-duration", HTMLInputElement);
  const volume = control("training-options-volume", HTMLSelectElement);
  const reminder = control("training-options-reminder", HTMLInputElement);
  const cancel = control("training-options-cancel", HTMLButtonElement);
  const note = control("training-options-note", HTMLParagraphElement);
  const saved = control("training-options-saved", HTMLParagraphElement);
  const listeners = { signal };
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
    },
    listeners,
  );
  cancel.addEventListener("click", () => dialog.close(), listeners);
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
        dialog.close();
      } catch {
        note.textContent = "浏览器暂时无法保存本次设置，请重试。";
      }
    },
    listeners,
  );
  signal.addEventListener(
    "abort",
    () => {
      if (dialog.open) dialog.close();
      settings.hidden = true;
      saved.textContent = "";
    },
    { once: true },
  );
}
