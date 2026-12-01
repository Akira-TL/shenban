import { familyDate as dateOnly } from "../../dates.ts";
import { dialogFrame, element, notice } from "../../view/dom.ts";
import { familyDate, purposeLabels } from "../../view/presentation.ts";
import type { ConsentForm, ConsentPending } from "./contracts.ts";
import { busy } from "./forms.ts";
import { readablePolicy } from "./requests.ts";

function button(text: string, action: string): HTMLButtonElement {
  const node = element("button", "family-button family-button-quiet", text);
  node.type = "button";
  node.dataset.action = action;
  return node;
}

function documents(form: ConsentForm): HTMLElement {
  const section = element("section", "family-consent-policy");
  section.tabIndex = 0;
  section.setAttribute("role", "region");
  section.setAttribute("aria-label", "本次用途的完整文档");
  const policy = form.action === "create" ? form.context : form.snapshot;
  section.append(
    element("h3", "", form.action === "create" ? "本次用途的完整文档" : "这份同意对应的不可变文档"),
  );
  if (!policy) {
    if (form.action === "revoke")
      section.append(element("p", "family-muted", "当前历史全文尚未取得，撤回不需要新增同意。"));
    return section;
  }
  section.append(element("p", "family-muted", `文档版本：${policy.policyVersion ?? "尚未取得"}`));
  if (policy.reason) section.append(element("p", "family-inline-warning", policy.reason));
  for (const document of policy.documents) {
    const article = element("article", "family-document-section");
    article.append(
      element("h4", "", document.title),
      element("p", "family-document-text", document.text),
    );
    section.append(article);
  }
  if (!policy.documents.length)
    section.append(element("p", "family-inline-warning", "完整文档尚未返回，不能据此确认同意。"));
  return section;
}

function confirmation(form: ConsentForm): HTMLLabelElement {
  const label = element("label", "family-choice family-explicit-choice");
  const input = element("input");
  input.type = "checkbox";
  input.id = "family-consent-confirmed";
  input.name = "confirmed";
  input.dataset.action = "consent-write-field";
  input.checked = form.confirmed;
  input.required = true;
  label.htmlFor = input.id;
  const text =
    form.action === "create"
      ? `我已阅读上述完整文档，主动确认仅为${form.child.nickname}的${purposeLabels[form.purpose]}用途提交本次授权。`
      : `我已了解影响，确认撤回${form.child.nickname}当前的${purposeLabels[form.purpose]}同意。`;
  label.append(input, element("span", "", text));
  return label;
}

function createFields(form: ConsentForm, now: number): HTMLElement {
  const box = element("div", "family-consent-fields");
  if (form.context?.currentConsent)
    box.append(
      element(
        "p",
        "family-inline-warning",
        "本次会新建并选用这个用途的同意，原有同意作为历史保留，其他用途不会因此同意。",
      ),
    );
  if (form.purpose === "voice_synthesis")
    box.append(
      element(
        "p",
        "family-inline-warning",
        "本次确认码必须包含这位儿童本人对声线合成用途的独立确认。监护人勾选不能代替本人确认，服务器未核验通过不会建立同意。",
      ),
    );
  const codeLabel = element("label", "family-date-field", "本次授权确认码");
  codeLabel.htmlFor = "family-consent-code";
  const code = element("input");
  code.id = codeLabel.htmlFor;
  code.name = "code";
  code.type = "password";
  code.autocomplete = "off";
  code.spellcheck = false;
  code.maxLength = 256;
  code.required = true;
  code.value = form.code;
  code.dataset.action = "consent-write-field";
  code.setAttribute("aria-describedby", "family-consent-code-hint");
  const hint = element(
    "p",
    "family-muted",
    "填写受信渠道提供、与本次孩子和用途匹配的确认码。关闭时会清空。",
  );
  hint.id = "family-consent-code-hint";
  codeLabel.append(code);
  const dateLabel = element("label", "family-date-field", "有效至（可选）");
  dateLabel.htmlFor = "family-consent-expires-date";
  const date = element("input");
  date.id = dateLabel.htmlFor;
  date.name = "expiresDate";
  date.type = "date";
  date.value = form.expiresDate;
  date.min = dateOnly(now, form.timezone);
  date.dataset.action = "consent-write-field";
  dateLabel.append(date);
  box.append(
    codeLabel,
    hint,
    dateLabel,
    element(
      "p",
      "family-muted",
      `日期按家庭时区 ${form.timezone} 的当天结束处理；留空不设到期日，仍由本次用途政策和服务端校验。`,
    ),
    confirmation(form),
  );
  return box;
}

function revokeFields(form: ConsentForm): HTMLElement {
  const box = element("div", "family-consent-fields");
  const effect =
    form.purpose === "service"
      ? "撤回后停止依赖必要服务同意的新处理；已有记录及其他用途仍须分别管理，可以继续撤回其他用途。"
      : "撤回后停止这个用途的新处理；不替代其他用途的撤回。";
  box.append(
    element("p", "family-inline-warning", effect),
    element(
      "p",
      "family-muted",
      "后续处置可能需要任务执行。提交撤回不代表所有资料已删除，排队和未知进度会如实显示。",
    ),
  );
  if (form.consent)
    box.append(
      element(
        "p",
        "family-muted",
        `当前版本 ${form.consent.revision} · 同意时间 ${familyDate(form.consent.grantedAt, false, form.timezone)}`,
      ),
    );
  const label = element("label", "family-date-field", "撤回原因（1至2000字）");
  label.htmlFor = "family-consent-reason";
  const reason = element("textarea");
  reason.id = label.htmlFor;
  reason.name = "reason";
  reason.maxLength = 2000;
  reason.required = true;
  reason.value = form.reason;
  reason.dataset.action = "consent-write-field";
  label.append(reason);
  box.append(label, confirmation(form));
  return box;
}

export function consentEditorView(
  form: ConsentForm,
  pending: ConsentPending | null,
  problem: string | null,
  now: number,
): HTMLDialogElement {
  const dialog = dialogFrame(
    "family-consent-editor-dialog",
    pending ? "核对原用途提交" : form.action === "create" ? "确认单独用途同意" : "撤回当前用途同意",
    `${form.child.nickname} · ${purposeLabels[form.purpose]}，每种用途分别确认。`,
  );
  dialog.classList.add("family-consent-editor");
  const write = element("form", "family-dialog-body");
  write.id = "family-consent-write-form";
  write.method = "dialog";
  write.setAttribute("aria-busy", String(busy(form)));
  const feedback = notice(form.notice);
  if (feedback) write.append(feedback);
  if (problem) write.append(element("p", "family-inline-warning", problem));
  if (busy(form)) {
    const status = element(
      "p",
      "family-loading",
      form.phase === "submitting"
        ? "正在提交本次用途修改…"
        : form.phase === "querying"
          ? "正在查询原操作并核对当前事实…"
          : "正在核对当前身份与完整文档…",
    );
    status.setAttribute("role", "status");
    write.append(status);
  }
  if (pending) {
    write.append(
      element(
        "p",
        "family-inline-warning",
        "结果待核对，关闭不会撤销服务端原请求。不会自动换标识重发。",
      ),
      element("p", "family-muted", `原提交标识：${pending.operationId}`),
    );
  } else {
    write.append(documents(form));
    const ready =
      form.action === "create"
        ? Boolean(form.context && readablePolicy(form.context))
        : form.revokeVerified;
    if (ready && !form.requiresReload) {
      const fields = element("fieldset", "family-consent-inputs");
      fields.disabled = busy(form);
      fields.append(form.action === "create" ? createFields(form, now) : revokeFields(form));
      write.append(fields);
    }
  }
  const actions = element("div", "family-dialog-actions");
  actions.append(button(busy(form) ? "关闭并保留核对状态" : "取消并返回", "consent-write-close"));
  if (pending) {
    const query = button("查询原结果", "consent-write-query");
    query.disabled = busy(form);
    actions.append(query);
  } else {
    const ready =
      form.action === "create"
        ? Boolean(form.context && readablePolicy(form.context))
        : form.revokeVerified;
    const submit = element(
      "button",
      "family-button family-button-primary",
      !ready || form.requiresReload
        ? "重新读取完整文档"
        : form.action === "create"
          ? "确认本次用途同意"
          : "确认撤回这一用途",
    );
    submit.type = "submit";
    submit.dataset.action = "consent-write-submit";
    submit.disabled = busy(form) || problem !== null;
    actions.append(submit);
  }
  write.append(actions);
  dialog.append(write);
  return dialog;
}
