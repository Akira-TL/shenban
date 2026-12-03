import { grantScopes } from "../api/contracts.ts";
import type { ConfirmDialogState, FamilyAction, RangeDialogState } from "./contracts.ts";
import { actionButton, dialogFrame, element, emptyState, grantTarget, notice } from "./dom.ts";
import {
  familyDate,
  purposeLabels,
  purposeOrder,
  purposesText,
  scopeLabels,
  scopesText,
} from "./presentation.ts";

function choice(
  text: string,
  name: string,
  value: string,
  action: FamilyAction,
  checked: boolean,
  disabled: boolean,
): HTMLLabelElement {
  const label = element("label", "family-choice");
  const input = element("input");
  input.type = "checkbox";
  input.name = name;
  input.value = value;
  input.checked = checked;
  input.disabled = disabled;
  input.dataset.action = action;
  label.append(input, element("span", "", text));
  return label;
}

function summary(label: string, value: string): HTMLElement {
  const row = element("div");
  row.append(element("dt", "family-muted", label), element("dd", "", value));
  return row;
}

export function renderRangeDialog(state: RangeDialogState): HTMLDialogElement {
  const dialog = dialogFrame(
    "family-range-dialog",
    "修改授权配置",
    "先保存范围、用途与期限，再单独确认启用。",
  );
  const { context, draft } = state;
  const grant = context.currentGrant;
  if (grant && grant.childId !== state.child.childId) {
    dialog.append(
      emptyState(
        "请重新核对当前孩子",
        "授权资料与当前孩子不一致，请关闭后重新读取。",
        "warning-circle",
      ),
    );
    return dialog;
  }
  const subject = context.policy.subject;
  const form = element("form", "family-dialog-body family-range-form");
  form.id = "family-range-form";
  form.dataset.action = "grant-save";
  form.dataset.childId = state.child.childId;
  form.dataset.subjectId = subject.subjectId;
  form.dataset.subjectType = subject.subjectType;
  form.dataset.orgId = subject.orgId;
  if (grant) grantTarget(form, grant);
  form.setAttribute("aria-busy", String(state.busy));
  const introduction = element("dl", "family-confirm-summary");
  introduction.append(
    summary("当前孩子", state.child.nickname),
    summary("协同对象", subject.displayName),
  );
  introduction.append(summary("所属机构", subject.organizationName));
  introduction.append(summary("家庭时区", state.timezone));
  if (grant)
    introduction.append(summary("配置截止", familyDate(grant.expiresAt, true, state.timezone)));
  form.append(introduction);
  if (
    grant &&
    subject.subjectType === "person" &&
    grant.orgId.toLowerCase() !== subject.orgId.toLowerCase()
  )
    form.append(
      element(
        "p",
        "family-inline-warning",
        `该对象在${grant.subject.organizationName}已有配置。本次保存将改为${subject.organizationName}；原机构不再获得本条授权，新机构仍需单独确认启用。`,
      ),
    );
  const feedback = notice(state.notice);
  if (feedback) form.append(feedback);
  if (!context.policy.available)
    form.append(
      element(
        "p",
        "family-inline-warning",
        context.policy.reason ?? "当前对象尚不能启用授权，请核对后再试。",
      ),
    );
  if (state.errors.length) {
    const errors = element("ul", "family-field-errors");
    errors.id = "family-range-errors";
    errors.setAttribute("role", "alert");
    for (const error of state.errors) errors.append(element("li", "", error.message));
    form.append(errors);
  }
  const scopes = element("fieldset", "family-options");
  scopes.append(element("legend", "", "授权范围"));
  const assessmentAllowed =
    (subject.role === null || subject.role === "therapist") &&
    context.policy.scopes.includes("assessment.write") &&
    context.policy.roles.some(
      (rule) => rule.role === "therapist" && rule.scopes.includes("assessment.write"),
    );
  for (const scope of grantScopes) {
    const checked = draft.scopes.includes(scope);
    if (scope === "assessment.write" && !assessmentAllowed && !checked) continue;
    scopes.append(
      choice(
        scopeLabels[scope],
        "scopes",
        scope,
        "grant-scope",
        checked,
        state.busy || (!context.policy.scopes.includes(scope) && !checked),
      ),
    );
  }
  form.append(scopes);
  const write = choice(
    "我确认允许此对象修改训练计划",
    "confirmPlanWrite",
    "true",
    "grant-plan-write",
    draft.confirmPlanWrite,
    state.busy || !draft.scopes.includes("plan.write"),
  );
  write.classList.add("family-explicit-choice");
  form.append(write, element("p", "family-muted", "查看训练计划不会自动获得修改权限。"));
  if (!draft.scopes.length) {
    const empty = element("div", "family-inline-warning");
    empty.setAttribute("role", "status");
    empty.append(element("p", "", "请至少选择一项范围。若不再授权，请返回关闭该对象的授权。"));
    if (grant && (grant.status === "active" || grant.status === "configured")) {
      const revoke = actionButton(
        "关闭该对象授权",
        "grant-revoke",
        state.busy,
        "family-text-button",
      );
      grantTarget(revoke, grant);
      empty.append(revoke);
    }
    form.append(empty);
  }
  const purposes = element("fieldset", "family-options");
  purposes.append(element("legend", "", "使用用途"));
  for (const purpose of purposeOrder) {
    const required = purpose === "service";
    const checked = required || draft.purposes.includes(purpose);
    purposes.append(
      choice(
        required ? `${purposeLabels[purpose]}（必要）` : purposeLabels[purpose],
        "purposes",
        purpose,
        "grant-purpose",
        checked,
        state.busy || required || (!context.policy.purposes.includes(purpose) && !checked),
      ),
    );
  }
  const service = element("input");
  service.type = "hidden";
  service.name = "purposes";
  service.value = "service";
  purposes.append(service);
  form.append(
    purposes,
    element("p", "family-muted", "原始音频、个人声线和模型改进须分别选择，不会自动开启。"),
  );
  const dateLabel = element("label", "family-date-field");
  dateLabel.append(element("span", "", "有效至（按家庭时区）"));
  const date = element("input");
  date.id = "family-range-date";
  date.type = "date";
  date.name = "expiresDate";
  date.value = draft.expiresDate;
  date.min = state.minimumDate;
  date.required = true;
  date.disabled = state.busy;
  date.dataset.action = "grant-date";
  date.setAttribute("aria-describedby", "family-range-date-help");
  const dateHelp = element(
    "span",
    "family-muted",
    `新选日期按家庭时区 ${state.timezone} 的日期结束时计算；不修改日期时保留原截止时刻。`,
  );
  dateHelp.id = "family-range-date-help";
  dateLabel.append(date, dateHelp);
  form.append(dateLabel);
  const footer = element("div", "family-dialog-actions");
  footer.append(actionButton(state.busy ? "停止等待" : "取消", "dialog-close", false));
  const save = actionButton(
    state.busy ? "正在保存…" : "保存配置",
    "grant-save",
    state.busy ||
      !state.canSave ||
      !context.policy.available ||
      !draft.scopes.length ||
      (draft.scopes.includes("plan.write") && !draft.confirmPlanWrite),
    "family-button family-button-primary",
  );
  save.type = "submit";
  if (state.errors.length) save.setAttribute("aria-describedby", "family-range-errors");
  footer.append(save);
  form.append(footer);
  dialog.append(form);
  return dialog;
}

export function renderConfirmDialog(state: ConfirmDialogState): HTMLDialogElement {
  const enable = state.kind === "enable";
  const dialog = dialogFrame(
    "family-confirm-dialog",
    enable ? "确认启用授权" : "确认撤回授权",
    enable
      ? "请核对本次生效的孩子、对象、范围、用途和期限。"
      : "仅撤回当前对象，其他对象的授权保持各自状态。",
  );
  if (state.grant.childId !== state.child.childId) {
    dialog.append(
      emptyState(
        "请重新核对当前孩子",
        "授权资料与当前孩子不一致，请关闭后重新读取。",
        "warning-circle",
      ),
    );
    return dialog;
  }
  const body = element("div", "family-dialog-body");
  body.setAttribute("aria-busy", String(state.busy));
  const details = element("dl", "family-confirm-summary");
  details.append(
    summary("当前孩子", state.child.nickname),
    summary("授权对象", state.grant.subject.displayName),
  );
  details.append(summary("授权范围", scopesText(state.configuration.scopes)));
  details.append(summary("使用用途", purposesText(state.configuration.purposes)));
  details.append(summary("家庭时区", state.timezone));
  details.append(
    summary("有效至", familyDate(state.configuration.expiresAt, true, state.timezone)),
  );
  body.append(details);
  const feedback = notice(state.notice);
  if (feedback) body.append(feedback);
  body.append(
    element(
      "p",
      "family-muted",
      enable
        ? "确认后才启用上述配置；仅保存配置不会启用授权。"
        : "撤回后停止新的访问与处理；已经下载的副本无法远程抹除。",
    ),
  );
  const blockedEnable =
    enable && (state.grant.status === "expired" || state.grant.status === "revoked");
  if (blockedEnable)
    body.append(element("p", "family-inline-warning", "请先修改并重新保存配置，再单独确认启用。"));
  const confirm = choice(
    "我已核对当前孩子、对象、范围、用途与期限",
    "authorizationConfirmed",
    "true",
    "grant-confirm-check",
    state.confirmed,
    state.busy,
  );
  body.append(confirm);
  const writeRequired = enable && state.configuration.scopes.includes("plan.write");
  if (writeRequired)
    body.append(
      choice(
        "我确认允许此对象修改训练计划",
        "confirmPlanWrite",
        "true",
        "grant-confirm-plan-write",
        state.planWriteConfirmed,
        state.busy,
      ),
    );
  const assessmentRequired = enable && state.configuration.scopes.includes("assessment.write");
  if (assessmentRequired)
    body.append(
      choice(
        "我确认允许获授权的康复师管理评估任务",
        "confirmAssessmentWrite",
        "true",
        "grant-confirm-assessment-write",
        state.assessmentWriteConfirmed,
        state.busy,
      ),
    );
  const actions = element("div", "family-dialog-actions");
  actions.append(actionButton(state.busy ? "停止等待" : "取消", "dialog-close", false));
  const submit = actionButton(
    state.busy ? "正在处理…" : enable ? "确认启用" : "确认撤回",
    enable ? "grant-confirm-enable" : "grant-confirm-revoke",
    state.busy ||
      !state.canConfirm ||
      !state.confirmed ||
      blockedEnable ||
      (writeRequired && !state.planWriteConfirmed) ||
      (assessmentRequired && !state.assessmentWriteConfirmed),
    `family-button ${enable ? "family-button-primary" : "family-button-danger"}`,
  );
  grantTarget(submit, state.grant);
  actions.append(submit);
  body.append(actions);
  dialog.append(body);
  return dialog;
}
