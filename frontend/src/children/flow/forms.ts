import { isGender } from "../../onboarding/contracts.ts";
import type { ChildrenState } from "../state.ts";

export function readInput(state: ChildrenState, target: EventTarget | null): boolean {
  if (state.pending) return false;
  if (target instanceof HTMLInputElement) {
    if (target.id === "ch-search") state.search = target.value;
    const editor = state.editor;
    if (!editor) return false;
    if (target.name === "nickname") {
      editor.draft.nickname = target.value;
      const counter = document.getElementById("ch-nickname-count");
      const count = Array.from(target.value.normalize("NFC").trim()).length;
      if (counter)
        counter.textContent = `${count}${state.context?.rules ? `/${state.context.rules.nicknameLimit}` : ""}`;
    }
    if (target.name === "birthDate") editor.draft.birthDate = target.value;
    if (target.name === "ageYears") editor.draft.ageYears = target.value;
    if (target.name === "gender" && target.checked && isGender(target.value))
      editor.draft.gender = target.value;
    if (
      target.name === "ageMode" &&
      target.checked &&
      (target.value === "birthDate" || target.value === "ageYears")
    ) {
      editor.draft.ageMode = target.value;
      return true;
    }
  }
  if (target instanceof HTMLTextAreaElement && target.name === "reason" && state.archive) {
    state.archive.reason = target.value;
    if (target.value.normalize("NFC").trim() && state.archive.reasonError) {
      state.archive.reasonError = null;
      target.setAttribute("aria-invalid", "false");
      const error = document.getElementById("ch-reason-error");
      if (error) {
        error.textContent = "";
        error.hidden = true;
      }
    }
  }
  return false;
}
