import { actionButton, dialogFrame, element } from "../view/dom.ts";
import { familyDate as displayDate } from "../view/presentation.ts";
import { familyDate } from "../dates.ts";
import type { FamilyInvitation, FamilyInvitationContextReply } from "./contracts.ts";
import type { InvitationDraft } from "./compose.ts";
import { invitationExpiry, latestExpiry } from "./compose.ts";
import { invitationLabels, permissionsText } from "./presentation.ts";

export interface InvitationEditorState {
  mode: "compose" | "detail" | "pending";
  childName: string;
  zone: string;
  draft: InvitationDraft;
  policy: FamilyInvitationContextReply | null;
  record: FamilyInvitation | null;
  sharePath: string | null;
  manualCopy: boolean;
  message: string;
  busy: boolean;
  canForget: boolean;
}

function field(labelText: string, name: string, value: string, type = "text"): HTMLLabelElement {
  const label = element("label", "family-date-field", labelText);
  const input = element("input");
  input.type = type;
  input.name = name;
  input.id = "family-invite-" + name;
  input.autocomplete = "off";
  input.value = value;
  input.required = true;
  label.htmlFor = input.id;
  label.append(input);
  return label;
}

function row(label: string, content: string): HTMLElement {
  const block = element("div");
  block.append(element("dt", "family-muted", label), element("dd", "", content));
  return block;
}

function deadline(state: InvitationEditorState, policy: FamilyInvitationContextReply): HTMLElement {
  const label = element("label", "family-date-field", "邀请有效期");
  const select = element("select");
  select.name = "duration";
  select.id = "family-invite-duration";
  select.required = true;
  select.append(new Option("选择有效期", ""));
  const maximum = latestExpiry(policy);
  const start = Date.parse(policy.meta.serverTime);
  for (const [minutes, title] of [
    [60, "1小时"],
    [1440, "1天"],
    [10080, "7天"],
  ] as const) {
    if (start + minutes * 60000 < maximum) select.append(new Option(title, String(minutes)));
  }
  select.append(
    new Option(
      "最晚至 " + displayDate(new Date(maximum).toISOString(), false, state.zone),
      "maximum",
    ),
    new Option("指定分钟数", "custom"),
    new Option("选择截止日期", "date"),
  );
  select.value = state.draft.duration;
  label.htmlFor = select.id;
  label.append(select);
  return label;
}

function compose(state: InvitationEditorState, policy: FamilyInvitationContextReply): HTMLElement {
  const form = element("form", "family-dialog-body");
  form.id = "family-invitation-create-form";
  form.method = "dialog";
  const fields = element("fieldset", "family-invitation-fields");
  fields.disabled = state.busy;
  const contactLabel =
    policy.data.dataOrigin === "synthetic" ? "受邀人的本机测试账号标识" : "受邀人的联系方式";
  const rule = policy.data.rules.find((item) => item.role === "co_guardian");
  const summary = element("dl", "family-confirm-summary");
  summary.append(
    row("孩子", state.childName),
    row("受邀身份", "共同监护人"),
    row("可使用的权限", permissionsText(rule?.actions ?? [])),
  );
  fields.append(
    summary,
    field("家人称呼", "name", state.draft.name),
    field(contactLabel, "contact", state.draft.contact),
    deadline(state, policy),
  );
  if (state.draft.duration === "custom") {
    const minutes = field("从本次核对起算的分钟数", "minutes", state.draft.minutes, "number");
    const input = minutes.querySelector("input")!;
    input.min = "1";
    input.step = "1";
    fields.append(minutes);
  } else if (state.draft.duration === "date") {
    const date = field("截止日期（当天结束）", "date", state.draft.date, "date");
    const input = date.querySelector("input")!;
    input.min = familyDate(Date.parse(policy.meta.serverTime), state.zone);
    input.max = familyDate(latestExpiry(policy), state.zone);
    fields.append(date);
  }
  const cutoff = element("p", "family-muted");
  cutoff.id = "family-invite-expiry";
  updateDeadline(cutoff, state);
  fields.append(cutoff);
  const label = element("label", "family-choice family-explicit-choice");
  const check = element("input");
  check.id = "family-invite-confirmed";
  check.name = "confirmed";
  check.type = "checkbox";
  check.checked = state.draft.confirmed;
  check.required = true;
  label.append(check, element("span", "", "我已核对受邀人、权限和有效期"));
  fields.append(label);
  const actions = element("div", "family-dialog-actions");
  actions.append(actionButton(state.busy ? "停止等待" : "取消", "dialog-close"));
  const submit = element(
    "button",
    "family-button family-button-primary",
    state.busy ? "正在处理…" : "创建邀请",
  );
  submit.type = "submit";
  submit.disabled = state.busy;
  actions.append(submit);
  form.append(fields, actions);
  return form;
}

export function updateDeadline(node: HTMLElement, state: InvitationEditorState): void {
  node.textContent = "";
  if (!state.policy || !state.draft.duration) return;
  try {
    const end = invitationExpiry(state.draft, state.policy);
    node.textContent = "截止 " + displayDate(end, false, state.zone) + "（" + state.zone + "）";
  } catch (error) {
    if (state.draft.minutes || state.draft.date)
      node.textContent = error instanceof Error ? error.message : "请核对有效期。";
  }
}

function detail(state: InvitationEditorState, record: FamilyInvitation): HTMLElement {
  const body = element("div", "family-dialog-body");
  const facts = element("dl", "family-confirm-summary");
  facts.append(
    row("孩子", state.childName),
    row("家人称呼", record.name),
    row("身份", "共同监护人"),
    row("权限", permissionsText(record.scopes)),
    row("截止时间", displayDate(record.expiresAt, false, state.zone)),
    row("邀请状态", invitationLabels[record.effectiveStatus]),
  );
  body.append(facts);
  if (state.sharePath) {
    body.append(
      element(
        "p",
        "family-muted",
        "邀请已创建，请把链接交给这位家人。对方完成验证并接受后才会加入家庭。",
      ),
      actionButton(
        "复制邀请链接",
        "family-invitation-copy",
        state.busy,
        "family-button family-button-primary",
      ),
    );
    if (state.manualCopy) {
      const fallback = field(
        "手动复制邀请链接",
        "share",
        new URL(state.sharePath, location.origin).href,
      );
      fallback.querySelector("input")!.readOnly = true;
      body.append(fallback);
    }
  }
  body.append(actionButton("返回家庭", "dialog-close"));
  return body;
}

export function invitationEditorView(state: InvitationEditorState): HTMLDialogElement {
  const dialog = dialogFrame(
    "family-invitation-editor",
    state.mode === "compose"
      ? "邀请家人"
      : state.mode === "pending"
        ? "核对家庭邀请"
        : "家庭邀请详情",
    state.mode === "compose"
      ? "邀请家人共同照顾" + state.childName
      : state.childName + "的家庭邀请",
  );
  dialog.setAttribute("aria-busy", String(state.busy));
  if (state.message) {
    const message = element("p", "family-invitation-help", state.message);
    message.setAttribute("role", "status");
    dialog.append(message);
  }
  if (
    state.mode === "compose" &&
    state.policy?.data.available &&
    state.policy.data.rules.some((rule) => rule.actions.includes("child.read"))
  )
    dialog.append(compose(state, state.policy));
  else if (state.mode === "detail" && state.record) dialog.append(detail(state, state.record));
  else {
    const actions = element("div", "family-dialog-body");
    if (state.mode === "pending") {
      actions.append(actionButton("查询原操作", "family-invitation-recover", state.busy));
      if (state.canForget)
        actions.append(actionButton("仅结束本机查询", "family-invitation-forget", state.busy));
    }
    actions.append(actionButton(state.busy ? "停止等待" : "返回家庭", "dialog-close"));
    dialog.append(actions);
  }
  return dialog;
}
