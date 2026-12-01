import { restoreSession } from "../api.ts";
import type { IdentityResponse } from "../contracts.ts";
import { recipientLink } from "../../grants/flow/recipient.ts";
import "./styles.css";
import { shareable, sameSharingIdentity } from "./eligibility.ts";
import type { MembershipItem } from "./eligibility.ts";

export function collaborationEntry(
  session: IdentityResponse,
  member: MembershipItem,
  enabled: boolean,
): HTMLElement | null {
  if (!shareable(member, session.meta.serverTime)) return null;
  const root = document.createElement("div");
  root.className = "account-collaboration-link";
  const button = document.createElement("button");
  button.type = "button";
  button.className = "secondary-action";
  button.textContent = "复制协同链接";
  button.disabled = !enabled;
  const text = document.createElement("p");
  text.textContent = "家长核对孩子与范围并确认后才生效。";
  const feedback = document.createElement("p");
  feedback.setAttribute("role", "status");
  const fallback = document.createElement("input");
  fallback.type = "url";
  fallback.readOnly = true;
  fallback.hidden = true;
  fallback.setAttribute("aria-label", "可手动复制的协同链接");
  let generation = 0;
  button.addEventListener("click", () => {
    if (button.disabled || document.hidden || !root.isConnected) return;
    const attempt = ++generation;
    const controller = new AbortController();
    button.disabled = true;
    feedback.textContent = "正在核对当前机构资格…";
    fallback.hidden = true;
    fallback.value = "";
    void (async () => {
      try {
        const current = await restoreSession(
          AbortSignal.any([controller.signal, AbortSignal.timeout(15000)]),
        );
        if (attempt !== generation || !root.isConnected || document.hidden) return;
        const selected = current.data.memberships.find(
          (item) => item.membershipId === member.membershipId,
        );
        if (
          !sameSharingIdentity(session, current) ||
          !selected ||
          selected.revision !== member.revision ||
          selected.orgId !== member.orgId ||
          selected.role !== member.role ||
          !shareable(selected, current.meta.serverTime)
        )
          throw new Error("当前账号或机构资格已变化，请重新读取账号后获取链接。");
        const link = recipientLink(
          {
            subjectType: selected.role === "admin" ? "organization" : "person",
            subjectId: selected.role === "admin" ? selected.orgId : current.data.userId,
            orgId: selected.orgId,
          },
          location.origin,
        );
        try {
          if (!navigator.clipboard?.writeText) throw new Error("当前无法自动复制");
          await navigator.clipboard.writeText(link);
          if (attempt === generation && root.isConnected && !document.hidden)
            feedback.textContent = "已复制。家长仍需核对并明确确认授权。";
        } catch {
          if (attempt !== generation || !root.isConnected || document.hidden) return;
          fallback.value = link;
          fallback.hidden = false;
          fallback.focus();
          fallback.select();
          feedback.textContent = "自动复制未完成，请选中链接后手动复制。";
        }
      } catch (error: unknown) {
        if (attempt === generation && root.isConnected && !document.hidden)
          feedback.textContent =
            error instanceof Error ? error.message : "资格核对未完成，请重新读取账号。";
      } finally {
        if (attempt === generation && root.isConnected) button.disabled = !enabled;
      }
    })();
  });
  root.append(button, text, feedback, fallback);
  return root;
}
