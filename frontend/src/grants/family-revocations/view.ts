import { actionButton, dialogFrame, element, notice } from "../view/dom.ts";
import type { FamilyResource, RevocationForm } from "./model.ts";
import { eligible, kindOf, nameOf, validReason } from "./model.ts";

export const FAMILY_REVOCATION_FORM_ID = "family-revocation-form";
export const FAMILY_REVOCATION_QUERY_ACTION = "family-revocation-query";

export function dialogId(target: FamilyResource): string {
  return `family-${kindOf(target)}-revocation-dialog`;
}

export function updateControls(
  form: HTMLFormElement,
  draft: RevocationForm,
  busy: boolean,
  now: number,
): void {
  const reason = form.elements.namedItem("reason");
  const submit = form.querySelector<HTMLButtonElement>('button[type="submit"]');
  if (!(reason instanceof HTMLTextAreaElement) || !submit) return;
  const valid = validReason(draft.reason, kindOf(draft.target));
  const editing = draft.mode === "edit" || draft.mode === "retry";
  const error = draft.reason.length > 0 && !valid;
  reason.setAttribute("aria-invalid", String(error));
  const message = form.querySelector<HTMLElement>(".family-field-errors");
  if (message) message.hidden = !error;
  const available = eligible(draft.target, now);
  const stale = form.querySelector<HTMLElement>(".family-inline-warning");
  if (stale) stale.hidden = !editing || available;
  submit.disabled = !editing || busy || !valid || !draft.confirmed || !available;
}

export function revocationDialog(
  draft: RevocationForm,
  busy: boolean,
  now: number,
): HTMLDialogElement {
  const invitation = "invitationId" in draft.target;
  const title = invitation ? "撤回家庭邀请" : "撤销共同监护关系";
  const person = nameOf(draft.target);
  const dialog = dialogFrame(
    dialogId(draft.target),
    title,
    invitation
      ? `撤回发给「${person}」的邀请后，对方将无法通过这份邀请成为「${draft.childName}」的共同监护人。`
      : `撤销后，「${person}」将不能再凭这项共同监护关系访问「${draft.childName}」的资料，已登录的会话也会在下次访问时重新验权。`,
  );
  const form = element("form", "family-dialog-body family-revocation-form");
  form.id = FAMILY_REVOCATION_FORM_ID;
  const feedback = notice(draft.notice);
  if (feedback) form.append(feedback);
  const stale = element(
    "p",
    "family-inline-warning",
    invitation
      ? "这份邀请已到期或状态已变化，请刷新邀请列表。"
      : "这项关系当前无法撤销，请刷新成员列表。",
  );
  stale.setAttribute("role", "status");
  form.append(stale);
  const locked = busy || (draft.mode !== "edit" && draft.mode !== "retry");
  const label = element(
    "label",
    "family-date-field",
    invitation ? "撤回邀请的原因" : "撤销关系的原因",
  );
  const reason = element("textarea");
  reason.id = "family-revocation-reason";
  reason.name = "reason";
  reason.rows = 3;
  reason.required = true;
  reason.autocomplete = "off";
  reason.value = draft.reason;
  reason.disabled = locked;
  label.htmlFor = reason.id;
  const hint = element("span", "family-muted", "填写1至2000字。");
  hint.id = "family-revocation-reason-hint";
  const error = element("p", "family-field-errors", "请输入有效原因，去除首尾空白后限1至2000字。");
  error.id = "family-revocation-reason-error";
  error.setAttribute("role", "alert");
  reason.setAttribute("aria-describedby", hint.id + " " + error.id);
  label.append(reason);
  const choice = element("label", "family-choice family-explicit-choice");
  const confirm = element("input");
  confirm.type = "checkbox";
  confirm.name = "confirmed";
  confirm.id = "family-revocation-confirmed";
  confirm.checked = draft.confirmed;
  confirm.required = true;
  confirm.disabled = locked;
  choice.append(
    confirm,
    element(
      "span",
      "",
      invitation
        ? `我确认撤回「${draft.childName}」家庭发给「${person}」的邀请`
        : `我确认撤销「${person}」对「${draft.childName}」的这项共同监护关系`,
    ),
  );
  const actions = element("footer", "family-dialog-actions");
  actions.append(actionButton(busy || draft.mode === "pending" ? "收起" : "取消", "dialog-close"));
  if (draft.mode === "pending" || draft.mode === "retry") {
    const query = element("button", "family-button family-button-soft", "查询原操作");
    query.type = "button";
    query.dataset.action = FAMILY_REVOCATION_QUERY_ACTION;
    query.disabled = busy;
    actions.append(query);
  }
  const submit = element(
    "button",
    "family-button family-button-danger",
    busy ? "正在核对…" : draft.mode === "retry" ? "使用原标识重试" : title,
  );
  submit.type = "submit";
  actions.append(submit);
  form.append(label, hint, error, choice, actions);
  dialog.append(form);
  updateControls(form, draft, busy, now);
  return dialog;
}
