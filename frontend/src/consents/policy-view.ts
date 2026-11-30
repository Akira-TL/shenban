import type { ConsentPolicySnapshot, ConsentPurpose } from "./contracts.ts";

export interface ConsentPolicyView {
  readonly dialog: HTMLDialogElement;
  readonly close: HTMLButtonElement;
  readonly back: HTMLButtonElement;
  readonly retry: HTMLButtonElement;
  readonly body: HTMLElement;
  readonly status: HTMLParagraphElement;
  readonly error: HTMLParagraphElement;
  readonly content: HTMLDivElement;
}

const purposeNames: Readonly<Record<ConsentPurpose, string>> = {
  service: "必要服务",
  recognition_adaptation: "个人识别适配",
  voice_synthesis: "个人声线合成",
  model_improvement: "模型改进",
};

let nextId = 0;

function element<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className: string,
  text?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function button(text: string): HTMLButtonElement {
  const node = element("button", "sb-consent-button", text);
  node.type = "button";
  return node;
}

export function createConsentPolicyView(): ConsentPolicyView {
  const id = `sb-consent-policy-${++nextId}`;
  const dialog = element("dialog", "sb-consent-policy");
  const header = element("header", "sb-consent-header");
  const title = element("h2", "sb-consent-title", "历史同意文档");
  title.id = `${id}-title`;
  const close = button("×");
  close.classList.add("sb-consent-close");
  close.setAttribute("aria-label", "关闭历史同意文档并返回");
  header.append(title, close);
  const description = element(
    "p",
    "sb-consent-description",
    "查看这份同意签署时的完整文档。查看或关闭不会改变任何同意记录。",
  );
  description.id = `${id}-description`;
  dialog.setAttribute("aria-labelledby", title.id);
  dialog.setAttribute("aria-describedby", description.id);
  const body = element("div", "sb-consent-body");
  body.tabIndex = 0;
  body.setAttribute("role", "region");
  body.setAttribute("aria-label", "完整文档，可滚动阅读");
  const status = element("p", "sb-consent-status");
  status.setAttribute("role", "status");
  status.setAttribute("aria-live", "polite");
  status.setAttribute("aria-atomic", "true");
  const error = element("p", "sb-consent-error");
  error.setAttribute("role", "alert");
  error.tabIndex = -1;
  error.hidden = true;
  const content = element("div", "sb-consent-content");
  body.append(status, error, content);
  const footer = element("footer", "sb-consent-footer");
  const retry = button("重新读取文档");
  retry.hidden = true;
  const back = button("关闭并返回");
  back.classList.add("sb-consent-button-primary");
  footer.append(retry, back);
  dialog.append(header, description, body, footer);
  return { dialog, close, back, retry, body, status, error, content };
}

function metadata(list: HTMLDListElement, label: string, value: string): void {
  list.append(element("dt", "sb-consent-label", label), element("dd", "sb-consent-value", value));
}

export function renderConsentPolicy(view: ConsentPolicyView, policy: ConsentPolicySnapshot): void {
  const fragment = document.createDocumentFragment();
  const list = element("dl", "sb-consent-metadata");
  metadata(list, "同意用途", purposeNames[policy.purpose]);
  metadata(list, "说明版本", policy.policyVersion ?? "待核对");
  if (policy.dataOrigin === "synthetic") metadata(list, "文档用途", "虚构资料测试");
  if (policy.provisional) metadata(list, "审阅状态", "尚待正式审阅");
  if (policy.approvedAt) {
    const time = new Intl.DateTimeFormat("zh-CN", {
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      timeZoneName: "short",
    }).format(new Date(policy.approvedAt));
    metadata(list, "记录的审阅时间", time);
  }
  fragment.append(list);
  if (policy.reason) fragment.append(element("p", "sb-consent-note", policy.reason));
  for (const item of policy.documents) {
    const section = element("section", "sb-consent-document");
    section.append(
      element("h3", "sb-consent-document-title", item.title),
      element("div", "sb-consent-document-text", item.text),
    );
    fragment.append(section);
  }
  view.content.replaceChildren(fragment);
  view.status.textContent = `已读取这份同意的全部${policy.documents.length}份文档。`;
  view.body.scrollTop = 0;
}
