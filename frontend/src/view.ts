import { setIcon } from "./icons.ts";
import type { InputSource, Session } from "./state.ts";

function required<T extends HTMLElement>(selector: string): T {
  const element = document.querySelector<T>(selector);
  if (!element) throw new Error(`缺少页面元素：${selector}`);
  return element;
}

export const elements = {
  record: required<HTMLButtonElement>("#record-button"),
  orb: required<HTMLButtonElement>("#record-orb"),
  recordIcon: required<HTMLSpanElement>("#record-icon"),
  recordLabel: required<HTMLSpanElement>("#record-label"),
  recordHint: required<HTMLParagraphElement>("#record-hint"),
  file: required<HTMLInputElement>("#audio-file"),
  upload: required<HTMLButtonElement>("#upload-button"),
  type: required<HTMLButtonElement>("#type-button"),
  example: required<HTMLButtonElement>("#example-button"),
  cancel: required<HTMLButtonElement>("#cancel-request"),
  draft: required<HTMLTextAreaElement>("#draft-text"),
  draftSource: required<HTMLElement>("#draft-source"),
  editHint: required<HTMLElement>("#edit-hint"),
  confirm: required<HTMLButtonElement>("#confirm-button"),
  modifyDraft: required<HTMLButtonElement>("#modify-draft-button"),
  original: required<HTMLDetailsElement>("#review-original"),
  originalText: required<HTMLElement>("#review-original-text"),
  listen: required<HTMLButtonElement>("#listen-button"),
  audio: required<HTMLAudioElement>("#recording-audio"),
  confirmed: required<HTMLParagraphElement>("#confirmed-text"),
  speak: required<HTMLButtonElement>("#speak-button"),
  speakIcon: required<HTMLSpanElement>("#speak-icon"),
  speakLabel: required<HTMLSpanElement>("#speak-label"),
  edit: required<HTMLButtonElement>("#edit-button"),
  next: required<HTMLButtonElement>("#new-button"),
  home: required<HTMLAnchorElement>("#brand-home"),
  navExpress: required<HTMLButtonElement>("#nav-express"),
  navPhrases: required<HTMLButtonElement>("#nav-phrases"),
  navHelp: required<HTMLButtonElement>("#nav-help"),
  helpButton: required<HTMLButtonElement>("#help-button"),
  help: required<HTMLDialogElement>("#help-dialog"),
  closeHelp: required<HTMLButtonElement>("#close-help-button"),
};

const sourceLabels: Record<InputSource, string> = {
  recognition: "识别结果",
  phrase: "常用表达",
  typed: "手动输入",
  example: "研究示例",
};

export function notify(message = ""): void {
  const notice = required<HTMLElement>("#notice");
  notice.textContent = message;
  notice.hidden = !message;
}

export function showSession(session: Session, hasAudio: boolean, moveFocus = true): void {
  for (const screen of ["speak", "review", "show"] as const) {
    required<HTMLElement>(`#screen-${screen}`).hidden = screen !== session.screen;
  }
  document.querySelectorAll<HTMLElement>("[data-step]").forEach((step) => {
    if (step.dataset.step === session.screen) step.setAttribute("aria-current", "step");
    else step.removeAttribute("aria-current");
  });
  if (session.screen === "review") {
    const changed = session.originalText !== undefined && session.originalText !== session.text;
    elements.draft.value = session.text;
    elements.draftSource.textContent = changed ? "修改后的文字" : sourceLabels[session.source];
    elements.listen.hidden = !hasAudio;
    elements.confirm.disabled = !session.text.trim();
    elements.editHint.hidden = session.source !== "example";
    elements.editHint.textContent = elements.editHint.hidden ? "" : "此示例来自研究录音。";
    elements.original.hidden = !changed;
    elements.originalText.textContent = changed ? (session.originalText ?? "") : "";
  } else {
    elements.original.hidden = true;
    elements.original.open = false;
    elements.originalText.textContent = "";
  }
  if (session.screen === "show") {
    elements.confirmed.textContent = session.text;
    elements.confirmed.dataset.length = session.text.length > 12 ? "long" : "short";
    elements.speak.hidden = session.receipt !== undefined;
  } else {
    elements.confirmed.textContent = "";
  }
  if (session.screen === "speak") elements.draft.value = "";
  if (moveFocus) required<HTMLElement>(`#${session.screen}-title`).focus({ preventScroll: true });
}

export function setRecordMode(mode: "idle" | "recording" | "busy"): void {
  elements.record.dataset.mode = mode;
  elements.orb.dataset.mode = mode;
  elements.record.disabled = mode === "busy";
  elements.orb.disabled = mode === "busy";
  elements.record.setAttribute("aria-busy", String(mode === "busy"));
  elements.orb.setAttribute("aria-busy", String(mode === "busy"));
  for (const button of [elements.record, elements.orb])
    button.setAttribute("aria-pressed", String(mode === "recording"));
  const names = { idle: "mic", recording: "square", busy: "loader-circle" } as const;
  setIcon(elements.recordIcon, names[mode]);
  setIcon(elements.orb, names[mode]);
  elements.orb.setAttribute("aria-label", mode === "recording" ? "结束录音" : "开始录音");
  elements.recordLabel.textContent = { idle: "开始录音", recording: "结束录音", busy: "正在处理" }[
    mode
  ];
  elements.recordHint.textContent =
    mode === "recording" ? "正在录音，点击按钮结束" : "点一下开始，再点一下结束";
  document.querySelectorAll<HTMLButtonElement>("[data-input-action]").forEach((button) => {
    button.disabled = mode !== "idle";
  });
}

export function showBusy(busy: boolean, message = "正在识别，请稍候…"): void {
  required<HTMLElement>("#processing").hidden = !busy;
  required<HTMLElement>("#processing-message").textContent = message;
}

export function showSpeaking(active: boolean): void {
  elements.speakLabel.textContent = active ? "停止播放" : "播放标准语音";
  setIcon(elements.speakIcon, active ? "square" : "volume-2");
}
