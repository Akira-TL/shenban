import { isUuid } from "../contracts.ts";
import type { Child } from "../contracts.ts";
import type { Notice } from "../state.ts";

export function escape(value: string): string {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

export function icon(name: string): string {
  return `<i class="ph-duotone ph-${name}" aria-hidden="true"></i>`;
}

export function button(
  action: string,
  text: string,
  disabled = false,
  className = "ch-secondary",
  id = "",
): string {
  return `<button type="button" class="${className}" data-action="${action}"
    ${action === "close-dialog" ? 'aria-label="关闭窗口"' : ""}
    ${id ? `data-child-id="${escape(id)}"` : ""} ${disabled ? "disabled" : ""}>${text}</button>`;
}

export function avatar(child: Child, className = "ch-avatar"): string {
  const src =
    child.avatarAssetId && isUuid(child.avatarAssetId)
      ? `/api/v1/assets/avatar/${encodeURIComponent(child.avatarAssetId)}`
      : "/assets/brand/companion.png";
  return `<img class="${className}" data-child-avatar src="${escape(src)}"
    alt="${escape(child.nickname)}的头像" width="72" height="72" referrerpolicy="same-origin" />`;
}

export function notice(value: Notice | null, id = ""): string {
  if (!value) return "";
  return `<div class="ch-notice" data-tone="${value.tone}" role="${value.tone === "error" ? "alert" : "status"}"
    ${id ? `id="${id}"` : ""} tabindex="-1"><p>${escape(value.message)}</p>
    ${value.requestId ? `<p class="ch-reference">请求标识：${escape(value.requestId)}</p>` : ""}</div>`;
}

export function origin(child: Child): string {
  return child.dataOrigin === "synthetic" ? '<span class="ch-test-label">虚构测试资料</span>' : "";
}
