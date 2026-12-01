import type { GrantView } from "../api/index.ts";
import type { FamilyDialog } from "./dialog.ts";
import { actionButton, dialogFrame, element } from "../view/dom.ts";

export function showGrantRead(
  dialog: FamilyDialog,
  restore: () => HTMLElement | null,
  cancel: () => void,
): void {
  const node = dialogFrame(
    "family-grant-read-dialog",
    "正在核对当前授权",
    "只读取服务端当前事实，不会保存或启用授权。",
  );
  const body = element("div", "family-dialog-body");
  const waiting = element("p", "family-loading", "正在读取对象、机构及当前授权，请稍候…");
  waiting.setAttribute("role", "status");
  body.setAttribute("aria-busy", "true");
  body.append(waiting, actionButton("取消读取并返回", "dialog-close", false));
  node.append(body);
  dialog.show(node, restore, cancel);
}

export function completedMessage(current: GrantView): string {
  if (current.status === "revoked") return "这位对象的授权已撤回。";
  if (current.status === "configured") return "配置已保存，尚未启用；请单独确认启用。";
  if (current.needsConfirmation) return "配置已保存，新增范围和延长部分仍待单独确认。";
  if (current.effectiveStatus === "blocked")
    return "配置已保存，当前访问条件尚未满足；请核对用途同意及对象状态。";
  return "当前授权已重新读取，权限按已确认范围生效。";
}
