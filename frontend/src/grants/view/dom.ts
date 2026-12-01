import type { AvatarPreview, FamilyAction, GrantView, ViewNotice } from "./contracts.ts";

export type IconName =
  | "arrow-left"
  | "arrows-clockwise"
  | "buildings"
  | "calendar-blank"
  | "caret-down"
  | "caret-right"
  | "chart-bar"
  | "check"
  | "clipboard-text"
  | "file-lock"
  | "file-text"
  | "graduation-cap"
  | "house"
  | "info"
  | "lock-key"
  | "microphone"
  | "shield-check"
  | "stack"
  | "user"
  | "user-circle"
  | "user-plus"
  | "users"
  | "warning-circle"
  | "x"
  | "chat-text";

export function element<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className = "",
  text?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

export function icon(name: IconName): HTMLElement {
  const node = element("i", `ph ph-${name}`);
  node.setAttribute("aria-hidden", "true");
  return node;
}

export function actionButton(
  text: string,
  action: FamilyAction,
  disabled = false,
  className = "family-button family-button-quiet",
  symbol?: IconName,
): HTMLButtonElement {
  const button = element("button", className);
  button.type = "button";
  button.dataset.action = action;
  button.disabled = disabled;
  if (symbol) button.append(icon(symbol));
  if (text) button.append(element("span", "", text));
  return button;
}

export function grantTarget(node: HTMLElement, grant: GrantView): void {
  node.dataset.childId = grant.childId;
  node.dataset.grantId = grant.grantId;
  node.dataset.subjectId = grant.subjectId;
  node.dataset.subjectType = grant.subjectType;
  node.dataset.revision = String(grant.revision);
}

export function avatar(preview: AvatarPreview | null, symbol: IconName = "user"): HTMLElement {
  const frame = element("span", "family-avatar");
  if (preview) {
    const image = element("img");
    image.src = preview.previewUrl;
    image.alt = preview.label;
    image.width = 40;
    image.height = 40;
    image.decoding = "async";
    frame.append(image);
  } else frame.append(icon(symbol));
  return frame;
}

export function notice(value: ViewNotice | null, dismissible = false): HTMLElement | null {
  if (!value) return null;
  const node = element("div", `family-notice family-notice-${value.tone}`);
  node.setAttribute("role", value.tone === "error" ? "alert" : "status");
  node.append(icon(value.tone === "error" ? "warning-circle" : "info"));
  node.append(element("p", "", value.message));
  if (dismissible) {
    const close = actionButton("", "notice-dismiss", false, "family-icon-button", "x");
    close.setAttribute("aria-label", "关闭提示");
    node.append(close);
  }
  return node;
}

export function emptyState(title: string, message: string, symbol: IconName = "info"): HTMLElement {
  const box = element("div", "family-empty");
  box.append(icon(symbol), element("h3", "", title), element("p", "family-muted", message));
  return box;
}

export function dialogFrame(id: string, title: string, description: string): HTMLDialogElement {
  const dialog = element("dialog", "family-view family-dialog");
  dialog.id = id;
  dialog.setAttribute("aria-labelledby", `${id}-title`);
  dialog.setAttribute("aria-describedby", `${id}-description`);
  const header = element("header", "family-dialog-header");
  const heading = element("h2", "", title);
  heading.id = `${id}-title`;
  heading.tabIndex = -1;
  const close = actionButton("", "dialog-close", false, "family-icon-button", "x");
  close.setAttribute("aria-label", "关闭并返回");
  header.append(heading, close);
  const lead = element("p", "family-muted family-dialog-lead", description);
  lead.id = `${id}-description`;
  dialog.append(header, lead);
  return dialog;
}
