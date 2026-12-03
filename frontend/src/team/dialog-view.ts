import type { MemberInvitationContext } from "../member-invitations/contracts.ts";
import type { MemberRole } from "../members/contracts.ts";
import type { TeamDialogState } from "./dialog-contracts.ts";
import "./dialog.css";

const roles: Readonly<Record<MemberRole, string>> = {
  therapist: "康复师",
  collaborator: "协同人员",
  teacher: "教师",
  algorithm: "算法研发",
  annotator: "数据标注",
  support: "运营支持",
  reviewer: "审核人员",
  release_executor: "发布执行人员",
  admin: "管理员",
};

const actionLabels: ReadonlyMap<string, string> = new Map([
  ["members.read", "查看成员"],
  ["members.invite", "邀请成员"],
  ["members.update", "修改成员权限"],
  ["audit.read", "查看变更记录"],
]);

interface FormAccess {
  context: MemberInvitationContext | null;
  roles: readonly MemberRole[];
  resources: readonly string[];
  actions: readonly string[];
  grantedResources: readonly string[];
  grantedActions: readonly string[];
  problem: string | null;
}

interface ActiveField {
  id: string;
  name: string | null;
  choice: string | null;
  start: number | null;
  end: number | null;
  direction: "forward" | "backward" | "none" | null;
  scrollTop: number;
}

function escape(value: string): string {
  return value.replace(/[&<>"']/g, (character) => {
    return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[character] ?? "";
  });
}

function access(state: TeamDialogState): FormAccess {
  const candidate = state.context;
  const context =
    candidate?.orgId === state.orgId &&
    candidate.policy.orgId === state.orgId &&
    candidate.policy.available
      ? candidate
      : null;
  const member = state.kind === "edit" && state.member?.orgId === state.orgId ? state.member : null;
  const allowedRoles = context?.policy.rules.map((rule) => rule.role) ?? [];
  const availableRoles = [...new Set([...allowedRoles, ...(member ? [member.role] : [])])];
  const rule = context?.policy.rules.find((entry) => entry.role === state.draft.role);
  const retainingRole = member?.role === state.draft.role;
  const originalActions = member?.actions ?? [];
  const resources = [...new Set([...(context?.resourceIds ?? []), ...(member?.resources ?? [])])];
  const actions = [...new Set([...(rule?.actions ?? []), ...originalActions])];
  const grantedResources = context?.resourceIds ?? [];
  const grantedActions = rule?.actions ?? [];
  const allowedResources = retainingRole ? resources : grantedResources;
  const allowedActions = retainingRole ? actions : grantedActions;
  let problem: string | null = null;
  if (state.kind === "invite" && !context) {
    problem = "尚未取得本机构可授予的权限，请重新读取后再邀请。";
  } else if (state.kind === "edit" && !member) {
    problem = "当前机构的成员记录不可用，请重新读取。";
  } else if (
    !availableRoles.includes(state.draft.role) ||
    state.draft.resourceIds.some((id) => !allowedResources.includes(id)) ||
    state.draft.actions.some((action) => !allowedActions.includes(action))
  ) {
    problem = "草稿包含当前不可授予的权限，请调整选择或重新读取；草稿已保留。";
  } else if (state.kind === "invite" && state.draft.resourceIds.length === 0) {
    problem = "请至少选择一项可访问的资源。";
  } else if (
    member &&
    !context &&
    Date.parse(state.draft.expiresAt) > Date.parse(member.expiresAt)
  ) {
    problem = "尚未取得可授予权限，仅可保留或缩短原有期限。";
  }
  return {
    context,
    roles: availableRoles,
    resources,
    actions,
    grantedResources,
    grantedActions,
    problem,
  };
}

function button(action: string, label: string, primary = false): string {
  return `<button type="button" id="team-dialog-${escape(action)}" data-action="${escape(action)}"
    class="team-dialog-button${primary ? " team-dialog-primary" : ""}">${escape(label)}</button>`;
}

function title(state: TeamDialogState): string {
  if (state.kind === "details") return "查看成员权限";
  if (state.kind === "invite") return "邀请成员";
  if (state.kind === "edit") return "修改成员权限";
  if (state.kind === "revoke") return "撤销邀请";
  return state.member?.status === "suspended" ? "恢复成员访问" : "停用成员访问";
}

function choiceFields(
  state: TeamDialogState,
  name: "resourceIds" | "actions",
  values: readonly string[],
  granted: readonly string[],
): string {
  const selected = state.draft[name];
  const resource = name === "resourceIds";
  const heading = resource ? "资源范围" : "允许的操作";
  const hint = resource
    ? "仅展示已读取的资源；其他资源按真实标识显示。"
    : "按当前角色逐项选择操作。";
  const options = state.kind === "edit" ? [...new Set([...values, ...selected])] : values;
  const choices = options
    .map((value, index) => {
      const retained = state.kind === "edit" && !granted.includes(value);
      const unavailable = !values.includes(value);
      const disabled =
        retained && state.member?.role !== state.draft.role && !selected.includes(value);
      const label = resource
        ? value === state.orgId
          ? state.orgName || value
          : value
        : (actionLabels.get(value) ?? value);
      return `<label class="team-dialog-choice" for="team-dialog-${name}-${index}">
        <input id="team-dialog-${name}-${index}" name="${name}" type="checkbox"
          value="${escape(value)}" ${selected.includes(value) ? "checked" : ""} ${disabled ? "disabled" : ""} />
        <span>${escape(label)}${label !== value ? `<code>${escape(value)}</code>` : ""}
          ${
            unavailable
              ? '<small class="team-dialog-retained">当前不可授予，可取消选择</small>'
              : retained
                ? '<small class="team-dialog-retained">原有权限，仅保留／移除</small>'
                : ""
          }</span></label>`;
    })
    .join("");
  return `<fieldset class="team-dialog-choice-group" aria-describedby="team-dialog-${name}-hint">
    <legend>${heading}</legend><p id="team-dialog-${name}-hint" class="team-dialog-hint">${hint}</p>
    <div class="team-dialog-choices">${choices || `<p class="team-dialog-hint">暂无可选择的${heading}。</p>`}
    </div></fieldset>`;
}

function currentMember(state: TeamDialogState): string {
  const member = state.member;
  if (!member || member.orgId !== state.orgId) return "";
  const date = new Date(member.expiresAt);
  const time = Number.isFinite(date.getTime())
    ? date.toLocaleString("zh-CN", { hour12: false, timeZoneName: "short" })
    : member.expiresAt;
  const resources = member.resources.map((id) =>
    id === state.orgId ? `${state.orgName || id}（${id}）` : id,
  );
  return `<details class="team-dialog-current" id="team-dialog-current" ${state.kind === "details" ? "open" : ""}>
    <summary id="team-dialog-current-toggle">当前已保存权限 · 版本 ${escape(String(member.revision))}</summary>
    <dl><div><dt>角色</dt><dd>${roles[member.role]}</dd></div>
      <div><dt>资源范围</dt><dd>${escape(resources.join("、") || "未分配资源")}</dd></div>
      <div><dt>允许的操作</dt><dd>${escape(member.actions.join("、") || "未授予操作")}</dd></div>
      <div><dt>有效期至</dt><dd><time datetime="${escape(member.expiresAt)}">${escape(time)}</time></dd></div>
    </dl></details>`;
}

function assignment(state: TeamDialogState, permissions: FormAccess): string {
  const invite = state.kind === "invite";
  const member = state.member?.orgId === state.orgId ? state.member : null;
  const selectedRole = permissions.roles.includes(state.draft.role);
  const options = permissions.roles
    .map(
      (role) =>
        `<option value="${role}" ${role === state.draft.role ? "selected" : ""}>${roles[role]}${
          permissions.context?.policy.rules.some((rule) => rule.role === role)
            ? ""
            : "（仅保留现有角色）"
        }</option>`,
    )
    .join("");
  const fallback = !permissions.context && !invite;
  return `<div class="team-dialog-fields">
    ${
      !invite
        ? `${currentMember(state)}<p class="team-dialog-draft-label">待保存的修改（草稿）</p>
      <p class="team-dialog-hint">以下修改尚未保存；展开上方资料可核对当前版本。
        标为原有权限的项仅可保留或移除，更换角色时须按新角色的授权范围调整。</p>`
        : ""
    }
    <label class="team-dialog-field" for="team-dialog-name"><span>姓名${invite ? "（必填）" : ""}</span>
      <input id="team-dialog-name" name="name" type="text" maxlength="30" required
        value="${escape(invite ? state.draft.name : (member?.displayName ?? ""))}"
        ${invite ? 'autocomplete="off" autofocus' : "readonly"} /></label>
    ${
      invite
        ? `<label class="team-dialog-field" for="team-dialog-contact"><span>联系账号（必填）</span>
      <input id="team-dialog-contact" name="contact" type="text" maxlength="256" required
        autocomplete="off" spellcheck="false" value="${escape(state.draft.contact)}"
        aria-describedby="team-dialog-contact-hint" />
      <small id="team-dialog-contact-hint">填写接收邀请者可核验的账号。</small></label>`
        : ""
    }
    <label class="team-dialog-field" for="team-dialog-role"><span>角色（必填）</span>
      <select id="team-dialog-role" name="role" required>
        ${!selectedRole ? '<option value="" selected disabled>请选择可授予角色</option>' : ""}${options}
      </select></label>
    ${fallback ? '<p class="team-dialog-note">暂未取得可授予权限，仅可保留或缩减原有角色、资源和操作。</p>' : ""}
    ${choiceFields(state, "resourceIds", permissions.resources, permissions.grantedResources)}
    ${choiceFields(state, "actions", permissions.actions, permissions.grantedActions)}
    <label class="team-dialog-field" for="team-dialog-expiresAt"><span>成员有效期至（必填）</span>
      <input id="team-dialog-expiresAt" name="expiresAt" type="datetime-local" required step="60"
        value="${escape(state.draft.expiresAt)}" aria-describedby="team-dialog-time-hint" />
      <small id="team-dialog-time-hint">使用本机当地时间，请设置有效期限。</small></label>
    ${permissions.problem ? `<p class="team-dialog-warning">${escape(permissions.problem)}</p>` : ""}
  </div>`;
}

function confirmation(state: TeamDialogState): string {
  const revoke = state.kind === "revoke";
  const member = state.member?.orgId === state.orgId ? state.member : null;
  const invitation = state.invitation?.targetId === state.orgId ? state.invitation : null;
  const restoring = member?.status === "suspended";
  const name = revoke ? invitation?.name : member?.displayName;
  const role = revoke ? invitation?.role : member?.role;
  const impact = revoke
    ? "撤销后，原邀请将无法继续接受。已生效的成员权限需要在成员列表单独管理。"
    : restoring
      ? "恢复后，成员可在有效期和授权范围内重新访问；旧会话和已失效邀请不会自动恢复。"
      : "停用后，该成员的当前会话将失效，其发出但尚未接受的邀请将无法继续接受。";
  return `<div class="team-dialog-confirmation"><p class="team-dialog-person">${escape(name ?? "记录暂不可用")}
      ${role ? `<span class="team-dialog-role">${roles[role]}</span>` : ""}</p>
    <p class="team-dialog-note">${impact}</p>
    ${!revoke ? '<p class="team-dialog-hint">机构必须保留有效管理员。恢复操作仍受有效期限和当前授权限制。</p>' : ""}
    ${
      revoke
        ? `<label class="team-dialog-field" for="team-dialog-reason"><span>撤销原因（必填）</span>
      <textarea id="team-dialog-reason" name="reason" rows="4" maxlength="2000" required
        aria-describedby="team-dialog-reason-hint">${escape(state.draft.reason)}</textarea>
      <small id="team-dialog-reason-hint">最多2000字，请勿填写密码等敏感信息。</small></label>`
        : ""
    }
    </div>`;
}

function safeTestLink(dialog: HTMLDialogElement, state: TeamDialogState): string | null {
  const result = state.result;
  if (
    result?.dataOrigin !== "synthetic" ||
    result.targetId !== state.orgId ||
    !result.acceptancePath
  )
    return null;
  if (result.status !== "invited" || result.deliveryStatus !== "not_sent") return null;
  const path = result.acceptancePath;
  if (!path.startsWith("/") || path.startsWith("//")) return null;
  try {
    const documentUrl = new URL(dialog.ownerDocument.URL);
    const link = new URL(path, documentUrl);
    if (!["localhost", "127.0.0.1", "[::1]"].includes(documentUrl.hostname)) return null;
    if (!["http:", "https:"].includes(link.protocol) || link.origin !== documentUrl.origin)
      return null;
    const fragment = new URLSearchParams(link.hash.slice(1));
    if (
      link.pathname !== "/invitations/accept" ||
      link.search ||
      [...fragment.keys()].length !== 2 ||
      fragment.getAll("invitationId").length !== 1 ||
      fragment.get("invitationId") !== result.invitationId ||
      fragment.getAll("token").length !== 1 ||
      !/^[A-Za-z0-9_-]{32,128}$/.test(fragment.get("token") ?? "")
    )
      return null;
    return `${link.pathname}${link.hash}`;
  } catch {
    return null;
  }
}

function completed(dialog: HTMLDialogElement, state: TeamDialogState): string {
  if (state.kind === "details") return currentMember(state);
  if (state.kind !== "invite") {
    const text = { edit: "成员权限已更新。", revoke: "邀请已撤销。", toggle: "成员状态已更新。" }[
      state.kind
    ];
    return `<p class="team-dialog-result">${text}</p>`;
  }
  const result = state.result;
  if (!result || result.targetId !== state.orgId) {
    return '<p class="team-dialog-result">创建结果已确认，请在邀请列表核对当前状态与投递情况。</p>';
  }
  const status = { invited: "待接受", accepted: "已接受", expired: "已过期", revoked: "已撤销" }[
    result.status
  ];
  const delivery =
    result.deliveryStatus === "not_sent"
      ? `${status}，尚未投递`
      : result.deliveryStatus === "delivered"
        ? `${status}，已投递`
        : `${status}，投递情况尚未确认`;
  const link = safeTestLink(dialog, state);
  return `<div class="team-dialog-completion"><p class="team-dialog-result">${delivery}</p>
    <p>${escape(result.name)} · ${roles[result.role]}</p>
    <p class="team-dialog-hint">邀请需对方验证并接受后，成员权限才会生效。</p>
    ${
      link
        ? `<div class="team-dialog-note"><a class="team-dialog-test-link" href="${escape(link)}"
      target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer">打开本机接受邀请测试页</a>
      <p>仅供本机测试，此链接不代表邀请已投递。</p></div>`
        : ""
    }</div>`;
}

function phaseMessage(state: TeamDialogState): string {
  if (state.phase === "loading") return "正在读取当前记录与权限，表单暂不可提交。";
  if (state.phase === "submitting") return "正在提交。关闭窗口不会撤销已提交的请求，请等待结果。";
  if (state.phase === "unknown")
    return "尚未确认操作是否已生效。请查询原操作或保持原内容重试；关闭窗口不表示撤销或回滚。";
  if (state.phase === "error")
    return "本次操作未完成，草稿已保留。可按提示调整，或重新读取当前版本。";
  return "";
}

function invalidTarget(state: TeamDialogState): boolean {
  if (state.kind === "edit")
    return (
      state.member?.orgId !== state.orgId || !["active", "suspended"].includes(state.member.status)
    );
  if (state.kind === "toggle") {
    return (
      state.member?.orgId !== state.orgId || !["active", "suspended"].includes(state.member.status)
    );
  }
  if (state.kind === "revoke")
    return state.invitation?.targetId !== state.orgId || state.invitation.status !== "invited";
  return false;
}

function footer(state: TeamDialogState, permissions: FormAccess): string {
  if (state.kind === "details") return button("dialog-close", "关闭", true);
  if (state.phase === "complete") return button("dialog-close", "关闭", true);
  if (state.phase === "unknown") {
    return `${button("dialog-close", "关闭")}${button("dialog-query", "查询原操作", true)}
      ${button("dialog-retry", "相同内容重试")}`;
  }
  const busy = state.phase === "loading" || state.phase === "submitting";
  const assignment = state.kind === "invite" || state.kind === "edit";
  const disabled = busy || invalidTarget(state) || (assignment && Boolean(permissions.problem));
  const submit =
    state.kind === "toggle"
      ? state.member?.status === "suspended"
        ? "确认恢复"
        : "确认停用"
      : { invite: "创建邀请", edit: "保存权限", revoke: "确认撤销" }[state.kind];
  return `${button("dialog-close", busy ? "关闭" : "取消")}
    ${
      !busy &&
      (state.phase === "error" || invalidTarget(state) || (assignment && permissions.problem))
        ? button("dialog-reload", "重新读取当前版本")
        : ""
    }
    <button type="submit" id="team-dialog-submit" class="team-dialog-button team-dialog-primary"
      ${disabled ? "disabled" : ""}>${state.phase === "submitting" ? "正在提交…" : submit}</button>`;
}

function captureFocus(dialog: HTMLDialogElement): ActiveField | null {
  const active = dialog.ownerDocument.activeElement;
  if (!(active instanceof HTMLElement) || !dialog.contains(active)) return null;
  const text =
    active instanceof HTMLInputElement || active instanceof HTMLTextAreaElement ? active : null;
  return {
    id: active.id,
    name: active.getAttribute("name"),
    choice: active instanceof HTMLInputElement && active.type === "checkbox" ? active.value : null,
    start: text?.selectionStart ?? null,
    end: text?.selectionEnd ?? null,
    direction: text?.selectionDirection ?? null,
    scrollTop: active.scrollTop,
  };
}

function restoreFocus(dialog: HTMLDialogElement, previous: ActiveField | null): void {
  if (!previous) return;
  const element = [...dialog.querySelectorAll<HTMLElement>("[id]")].find((candidate) =>
    previous.choice !== null
      ? candidate instanceof HTMLInputElement &&
        candidate.name === previous.name &&
        candidate.value === previous.choice
      : candidate.id === previous.id,
  );
  if (!element || element.matches(":disabled")) {
    dialog
      .querySelector<HTMLElement>("#team-dialog-dialog-query, #team-dialog-dialog-close")
      ?.focus({ preventScroll: true });
    return;
  }
  element.focus({ preventScroll: true });
  if (
    (element instanceof HTMLInputElement || element instanceof HTMLTextAreaElement) &&
    previous.start !== null
  ) {
    element.setSelectionRange(
      previous.start,
      previous.end ?? previous.start,
      previous.direction ?? "none",
    );
  }
  element.scrollTop = previous.scrollTop;
}

export function renderTeamDialog(dialog: HTMLDialogElement, state: TeamDialogState): void {
  const previous = captureFocus(dialog);
  const scrollTop = dialog.scrollTop;
  const expanded = dialog.querySelector<HTMLDetailsElement>("#team-dialog-current")?.open ?? false;
  const permissions = access(state);
  const content =
    state.kind === "details"
      ? currentMember(state)
      : state.kind === "invite" || state.kind === "edit"
        ? assignment(state, permissions)
        : confirmation(state);
  const complete = state.phase === "complete";
  const locked = ["loading", "submitting", "unknown"].includes(state.phase);
  const description =
    state.kind === "invite"
      ? "设置邀请对象、访问范围与有效期限。"
      : "核对机构、对象与变更影响后再确认。";
  dialog.classList.add("team-dialog", "team-dialog-mutation");
  dialog.setAttribute("aria-labelledby", "team-dialog-title");
  dialog.setAttribute("aria-describedby", "team-dialog-description");
  dialog.setAttribute(
    "aria-busy",
    String(state.phase === "loading" || state.phase === "submitting"),
  );
  dialog.innerHTML = `<form id="team-mutation-form" method="dialog" class="team-dialog-form">
    <header class="team-dialog-header"><div><p class="team-dialog-eyebrow">权限与成员</p>
      <h2 id="team-dialog-title" tabindex="-1">${title(state)}</h2></div>
      <button type="button" id="team-dialog-header-close" data-action="dialog-close"
        class="team-dialog-icon-button" aria-label="关闭对话框">×</button></header>
    <div class="team-dialog-body"><p id="team-dialog-description" class="team-dialog-description">${description}</p>
      <p class="team-dialog-organization">当前机构<span>${escape(state.orgName || state.orgId)}</span></p>
      <div class="team-dialog-feedback" role="${state.phase === "error" ? "alert" : "status"}"
        aria-live="${state.phase === "error" ? "assertive" : "polite"}" aria-atomic="true"
        ${!phaseMessage(state) && !state.message ? "hidden" : ""}>
        ${phaseMessage(state) ? `<p>${phaseMessage(state)}</p>` : ""}
        ${state.message ? `<p>${escape(state.message)}</p>` : ""}</div>
      ${
        complete
          ? completed(dialog, state)
          : `<fieldset class="team-dialog-inputs" ${locked ? "disabled" : ""}>
        <legend class="team-dialog-sr-only">${title(state)}表单</legend>
        ${content}
        ${invalidTarget(state) ? '<p class="team-dialog-warning">当前记录不可执行此操作，请重新读取当前版本。</p>' : ""}
      </fieldset>`
      }</div>
    <footer class="team-dialog-actions">${footer(state, permissions)}</footer></form>`;
  const current = dialog.querySelector<HTMLDetailsElement>("#team-dialog-current");
  if (current) current.open = state.kind === "details" || expanded;
  restoreFocus(dialog, previous);
  dialog.scrollTop = scrollTop;
}
