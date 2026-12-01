import type { FamilyPageState } from "./contracts.ts";
import { actionButton, avatar, element, icon } from "./dom.ts";
import { familyDate } from "./presentation.ts";
import { invitationLabels } from "../family-invitations/presentation.ts";

export function renderFamilySection(state: FamilyPageState, canManage: boolean): HTMLElement {
  const section = element("section", "family-members");
  section.setAttribute("aria-labelledby", "family-members-title");
  const heading = element("div", "family-section-heading");
  const title = element("h2", "", "家庭成员");
  title.id = "family-members-title";
  const selected = state.selectedChild;
  const matching = !!selected && state.family.childId === selected.childId;
  const primary = matching ? state.family.primaryGuardian : null;
  const verified =
    !!primary && primary.childId === selected?.childId && primary.relationshipVerified;
  const canInvite =
    canManage &&
    state.family.canInvite &&
    verified &&
    primary.identity.userId === state.session?.identity.userId;
  const invite = actionButton(
    "邀请家人",
    "family-invite",
    state.busy || !canInvite,
    "family-button family-button-soft",
    "user-plus",
  );
  invite.setAttribute("aria-describedby", "family-invitation-help");
  const refresh = actionButton(
    "",
    "family-members-refresh",
    state.busy || !canManage,
    "family-icon-button",
    "arrows-clockwise",
  );
  refresh.setAttribute("aria-label", "重新读取家庭成员和邀请");
  const actions = element("div", "family-member-heading-actions");
  actions.append(refresh, invite);
  heading.append(title, actions);
  section.append(heading);
  const collection = state.family.members;
  section.setAttribute(
    "aria-busy",
    String(collection.phase === "loading" || collection.loadingMore),
  );
  const members = element("ul", "family-member-list");
  if (verified) {
    const member = element("li", "family-member");
    const detail = element("div");
    const displayName =
      primary.identity.userId === state.session?.identity.userId
        ? state.session.identity.displayName
        : primary.identity.displayName;
    detail.append(element("strong", "", displayName), element("span", "family-muted", "主监护人"));
    member.append(avatar(null, "shield-check"), detail);
    members.append(member);
  }
  if (matching) {
    for (const value of collection.items) {
      if (value.guardianId.toLowerCase() === primary?.identity.userId.toLowerCase()) continue;
      const member = element("li", "family-member");
      const detail = element("div");
      detail.append(element("strong", "", value.displayName));
      detail.append(
        element(
          "span",
          "family-muted",
          (value.role === "co_guardian" ? "共同监护人" : "主监护人") +
            (value.accountStatus === "suspended" ? " · 账号已停用" : ""),
        ),
      );
      member.append(avatar(null, "user"), detail);
      if (canManage && value.role === "co_guardian" && value.relationshipStatus === "verified") {
        const revoke = actionButton(
          "撤销关系",
          "family-member-revoke",
          state.busy,
          "family-text-button",
        );
        revoke.dataset.childId = value.childId;
        revoke.dataset.relationshipId = value.relationshipId;
        revoke.setAttribute("aria-label", "撤销" + value.displayName + "的共同监护关系");
        member.append(revoke);
      }
      members.append(member);
    }
  }
  section.append(members);
  if (matching && collection.phase === "loading") {
    const loading = element("p", "family-muted", "正在读取家庭成员…");
    loading.setAttribute("role", "status");
    section.append(loading);
  }
  if (matching && collection.error) {
    const error = element("p", "family-inline-warning", collection.error);
    error.setAttribute("role", "status");
    section.append(error);
  }
  if (
    matching &&
    !collection.error &&
    !collection.hasMore &&
    (collection.phase === "ready" || collection.phase === "empty") &&
    members.childElementCount <= 1
  )
    section.append(element("p", "family-muted", "暂无其他已验证的家庭成员。"));
  if (matching && collection.hasMore)
    section.append(
      actionButton(
        collection.loadingMore ? "正在读取…" : "加载更多家庭成员",
        "family-members-more",
        state.busy || !canManage,
      ),
    );
  if (!verified)
    section.append(element("p", "family-muted", "主监护关系尚未核对，请重新读取家庭资料。"));
  const page = state.family.invitations;
  if (matching && page.items.length) {
    section.append(element("h3", "family-invitations-title", "家庭邀请记录"));
    const invitations = element("ul", "family-invitation-list");
    for (const value of page.items) {
      const item = element("li");
      const row = actionButton("", "family-invitation", state.busy, "family-invitation-row");
      row.dataset.invitationId = value.invitationId;
      row.append(icon("user-plus"));
      const detail = element("span");
      detail.append(element("strong", "", value.name + " · 共同监护人"));
      detail.append(
        element(
          "span",
          "family-muted",
          `邀请有效至 ${familyDate(value.expiresAt, true, state.timezone)}`,
        ),
      );
      row.append(
        detail,
        element("span", "family-badge", invitationLabels[value.effectiveStatus]),
        icon("caret-right"),
      );
      item.append(row);
      if (canManage && value.status === "invited") {
        const revoke = actionButton(
          "撤回邀请",
          "family-invitation-revoke",
          state.busy,
          "family-text-button",
        );
        revoke.dataset.childId = value.childId;
        revoke.dataset.invitationId = value.invitationId;
        revoke.setAttribute("aria-label", "撤回给" + value.name + "的家庭邀请");
        item.append(revoke);
      }
      invitations.append(item);
    }
    section.append(invitations);
  }
  if (matching && page.error)
    section.append(
      element("p", "family-inline-warning", page.error),
      actionButton("重试邀请列表", "family-invitations-refresh", state.busy),
    );
  if (matching && page.hasMore)
    section.append(
      actionButton(
        page.loadingMore ? "正在读取…" : "更多家庭邀请",
        "family-invitations-more",
        state.busy || page.loadingMore,
      ),
    );
  const help = element("p", "family-invitation-help");
  help.id = "family-invitation-help";
  help.append(icon("info"));
  help.append(
    element(
      "span",
      "",
      state.family.canInvite && matching
        ? canInvite
          ? "邀请须由对方验证身份并接受后生效。"
          : "请由当前孩子的主监护人发起家庭邀请。"
        : (state.family.invitationUnavailableReason ?? "家庭邀请验证尚未就绪，暂时无法发送。"),
    ),
  );
  section.append(help);
  return section;
}
