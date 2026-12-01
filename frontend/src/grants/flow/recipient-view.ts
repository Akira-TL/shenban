import type { ViewNotice } from "../view/contracts.ts";
import { actionButton, element, icon, notice } from "../view/dom.ts";

export interface RecipientDialogState {
  readonly value: string;
  readonly notice: ViewNotice | null;
  readonly busy: boolean;
}

export function renderRecipientDialog(state: RecipientDialogState): HTMLDialogElement {
  const dialog = element("dialog", "family-view family-dialog");
  dialog.id = "family-recipient-dialog";
  dialog.setAttribute("aria-labelledby", "family-recipient-title");
  dialog.setAttribute("aria-describedby", "family-recipient-guidance family-recipient-explanation");
  const header = element("header", "family-dialog-header");
  const title = element("h2", "", "核对协同对象");
  title.id = "family-recipient-title";
  title.tabIndex = -1;
  const close = actionButton("", "dialog-close", false, "family-icon-button", "x");
  close.setAttribute("aria-label", "关闭并返回");
  header.append(title, close);
  const guidance = element(
    "p",
    "family-muted family-dialog-lead",
    "请粘贴康复师、教师或机构提供的声伴协同链接",
  );
  guidance.id = "family-recipient-guidance";
  const form = element("form", "family-dialog-body");
  form.id = "family-recipient-form";
  form.dataset.action = "recipient-check";
  form.setAttribute("aria-busy", String(state.busy));
  const feedback = notice(state.notice);
  if (feedback) {
    feedback.id = "family-recipient-notice";
    form.append(feedback);
  }
  const label = element("label", "family-date-field");
  label.htmlFor = "family-recipient-link";
  label.append(element("span", "", "协同对象链接"));
  const input = element("input");
  input.id = "family-recipient-link";
  input.name = "recipientLink";
  input.type = "url";
  input.required = true;
  input.value = state.value;
  input.disabled = state.busy;
  input.autocomplete = "off";
  input.autocapitalize = "none";
  input.autofocus = true;
  input.spellcheck = false;
  input.dataset.action = "recipient-link";
  input.placeholder = "粘贴完整的声伴协同链接";
  input.setAttribute(
    "aria-describedby",
    feedback
      ? "family-recipient-explanation family-recipient-notice"
      : "family-recipient-explanation",
  );
  label.append(input);
  const explanation = element(
    "p",
    "family-muted",
    "链接只用于核对对象，孩子由你在本页选择。保存配置后仍需单独确认启用。",
  );
  explanation.id = "family-recipient-explanation";
  const actions = element("div", "family-dialog-actions");
  const submit = element("button", "family-button family-button-primary");
  submit.type = "submit";
  submit.dataset.action = "recipient-check";
  submit.disabled = state.busy;
  submit.append(icon("shield-check"), element("span", "", state.busy ? "正在核对…" : "核对对象"));
  actions.append(actionButton(state.busy ? "停止核对" : "取消", "dialog-close", false), submit);
  form.append(label, explanation, actions);
  dialog.append(header, guidance, form);
  return dialog;
}
