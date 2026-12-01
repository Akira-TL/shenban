import type {
  ConsentDocumentDialogState,
  ConsentListDialogState,
  FamilyPageState,
} from "./contracts.ts";
import { actionButton, dialogFrame, element, emptyState, icon, notice } from "./dom.ts";
import { consentStatus, familyDate, purposeLabels, purposeOrder } from "./presentation.ts";

export function renderConsentEntry(state: FamilyPageState): HTMLElement {
  const section = element("section", "family-consent-entry");
  const button = actionButton(
    "",
    "consents-open",
    state.busy || !state.selectedChild,
    "family-consent-entry-button",
  );
  button.setAttribute("aria-haspopup", "dialog");
  button.append(icon("file-lock"));
  const text = element("span");
  text.append(element("strong", "", "用途同意与撤回"));
  text.append(element("span", "family-muted", "必要服务、识别适配、个人声线、模型改进分别管理"));
  button.append(text, icon("caret-right"));
  section.append(button);
  if (state.consents.phase === "error" || state.consents.phase === "stale")
    section.append(
      element(
        "p",
        "family-inline-warning",
        state.consents.error ?? "用途同意尚未核对，打开后请重新读取。",
      ),
    );
  const hint = element("p", "family-consent-hint");
  hint.append(icon("info"), element("span", "", "撤回或到期后，停止新的访问。"));
  section.append(hint);
  return section;
}

export function renderConsentListDialog(state: ConsentListDialogState): HTMLDialogElement {
  const dialog = dialogFrame(
    "family-consents-dialog",
    "用途同意与撤回",
    `${state.child.nickname}的用途分别管理，拒绝可选用途不影响基础表达。`,
  );
  const body = element("div", "family-dialog-body");
  body.append(element("p", "family-muted", `时间按家庭时区 ${state.timezone} 显示。`));
  const page = state.consents;
  body.setAttribute("aria-busy", String(page.phase === "loading" || page.loadingMore));
  const feedback = notice(state.notice);
  if (feedback) body.append(feedback);
  const mismatch = page.items.some((consent) => consent.childId !== state.child.childId);
  if (page.phase === "forbidden") {
    body.append(
      emptyState("暂时无法查看用途同意", page.error ?? "请重新核对监护关系。", "lock-key"),
    );
  } else if (page.phase === "loading") {
    const loading = element("p", "family-loading", "正在读取用途同意…");
    loading.setAttribute("role", "status");
    body.append(loading);
  } else if (mismatch) {
    body.append(
      emptyState(
        "请重新核对当前孩子",
        "用途同意与当前孩子不一致，请关闭后重新读取。",
        "warning-circle",
      ),
    );
  } else {
    if (page.phase === "stale" || page.phase === "error") {
      const error = element(
        "p",
        "family-inline-warning",
        page.error ?? "这些同意记录尚未核对，请重新读取。",
      );
      error.setAttribute("role", "alert");
      body.append(error);
    }
    if (!page.items.length && (page.phase === "empty" || page.phase === "ready"))
      body.append(
        emptyState("暂无同意记录", "未读取到同意记录，不会自动同意可选用途。", "file-text"),
      );
    const list = element("ul", "family-consent-list");
    for (const consent of page.items) {
      const item = element("li", "family-consent-record");
      const heading = element("div", "family-section-heading");
      const status = consentStatus(consent, state.serverTime);
      const current = state.actions.currentConsentIds.includes(consent.consentId);
      heading.append(element("h3", "", purposeLabels[consent.purpose]));
      heading.append(element("span", "family-badge", current ? status : `历史记录 · ${status}`));
      item.append(heading);
      item.append(
        element(
          "p",
          "family-muted",
          `同意时间 ${familyDate(consent.grantedAt, false, state.timezone)}`,
        ),
      );
      item.append(
        element(
          "p",
          "family-muted",
          consent.expiresAt
            ? `有效至 ${familyDate(consent.expiresAt, true, state.timezone)}`
            : "未设定到期日，可单独撤回",
        ),
      );
      const actions = element("div", "family-consent-actions");
      const read = actionButton(
        "查看完整文档",
        "consent-document",
        state.busy || !state.actions.canReadDocuments,
        "family-text-button",
        "file-text",
      );
      read.dataset.consentId = consent.consentId;
      read.dataset.purpose = consent.purpose;
      read.dataset.childId = consent.childId;
      actions.append(read);
      if (current && status === "已同意") {
        const revoke = actionButton(
          "撤回该用途",
          "consent-revoke",
          state.busy || !state.actions.canRevoke || page.phase !== "ready",
          "family-text-button family-danger-text",
        );
        revoke.dataset.consentId = consent.consentId;
        revoke.dataset.purpose = consent.purpose;
        revoke.dataset.childId = consent.childId;
        actions.append(revoke);
      }
      item.append(actions);
      list.append(item);
    }
    body.append(list);
    if (page.error && page.phase === "ready")
      body.append(element("p", "family-inline-warning", page.error));
    if (page.hasMore)
      body.append(
        actionButton(
          page.loadingMore
            ? "正在读取更多同意记录…"
            : page.error
              ? "重试读取更多同意记录"
              : "读取更多同意记录",
          "consents-more",
          state.busy || page.loadingMore || page.phase !== "ready",
          "family-button family-load-more",
        ),
      );
    const create = element("fieldset", "family-options family-consent-create");
    create.append(element("legend", "", "分别查看与确认用途"));
    for (const purpose of purposeOrder) {
      const button = actionButton(
        purposeLabels[purpose],
        "consent-create",
        state.busy ||
          (page.phase !== "ready" && page.phase !== "empty") ||
          !state.actions.creatablePurposes.includes(purpose),
      );
      button.dataset.purpose = purpose;
      button.dataset.childId = state.child.childId;
      create.append(button);
    }
    body.append(create);
  }
  body.append(
    actionButton("重新读取用途同意", "consents-refresh", state.busy, undefined, "arrows-clockwise"),
  );
  dialog.append(body);
  return dialog;
}

export function renderConsentDocumentDialog(state: ConsentDocumentDialogState): HTMLDialogElement {
  const dialog = dialogFrame(
    "family-consent-document-dialog",
    "完整同意文档",
    "请阅读与本次同意对应的完整文档。",
  );
  const body = element("div", "family-dialog-body");
  const feedback = notice(state.notice);
  if (feedback) body.append(feedback);
  if (state.phase === "loading") {
    const loading = element("p", "family-loading", "正在读取完整文档…");
    loading.setAttribute("role", "status");
    body.append(loading);
  } else if (state.phase === "forbidden") {
    body.append(
      emptyState("暂时无法阅读此文档", "请核对当前孩子、账号与监护关系后重新打开。", "lock-key"),
    );
  } else if (state.phase === "ready" && state.snapshot?.childId === state.child.childId) {
    body.append(
      element(
        "p",
        "family-muted",
        `${state.child.nickname} · ${purposeLabels[state.snapshot.purpose]}`,
      ),
    );
    if (state.snapshot.policyVersion)
      body.append(element("p", "family-muted", `文档版本：${state.snapshot.policyVersion}`));
    for (const document of state.snapshot.documents) {
      const section = element("section", "family-document-section");
      section.append(
        element("h3", "", document.title),
        element("div", "family-document-text", document.text),
      );
      body.append(section);
    }
    if (!state.snapshot.documents.length)
      body.append(emptyState("完整文档尚未就绪", "请重新读取文档后再确认相关用途。", "file-text"));
  } else {
    body.append(
      emptyState("文档未能读取", "请重新读取；资料不一致时请关闭后重新打开。", "file-text"),
    );
  }
  if (state.phase !== "loading")
    body.append(
      actionButton("重新读取文档", "consent-document-retry", false, undefined, "arrows-clockwise"),
    );
  dialog.append(body);
  return dialog;
}
