import type { MemberInvitation } from "../member-invitations/contracts.ts";
import type { Member, MemberRole } from "../members/contracts.ts";
import type { TeamViewState } from "./contracts.ts";

const roles: Readonly<Record<MemberRole, string>> = {
  therapist: "康复师",
  collaborator: "协同人员",
  teacher: "教师",
  algorithm: "算法研发",
  annotator: "数据标注",
  support: "运营支持",
  reviewer: "审核员",
  release_executor: "发布执行人",
  admin: "管理员",
};

const memberStatuses: Readonly<Record<Member["status"], string>> = {
  active: "有效",
  suspended: "已停用",
  expired: "已过期",
  invited: "待接受",
};

const invitationStatuses: Readonly<Record<MemberInvitation["status"], string>> = {
  invited: "待接受",
  accepted: "已接受",
  expired: "已过期",
  revoked: "已撤销",
};

interface ButtonOptions {
  disabled?: boolean;
  primary?: boolean;
  icon?: string;
  id?: string;
  title?: string;
}

interface TeamElements {
  shell: HTMLElement;
  org: HTMLSelectElement;
  query: HTMLInputElement;
  role: HTMLSelectElement;
  status: HTMLSelectElement;
  content: HTMLElement;
  access: HTMLElement;
  table: HTMLElement;
  footer: HTMLElement;
  notice: HTMLElement;
  metrics: HTMLElement;
  testing: HTMLElement;
  account: HTMLElement;
  more: HTMLButtonElement;
  panel: HTMLElement;
}

const views = new WeakMap<HTMLElement, TeamElements>();
const dateFormat = new Intl.DateTimeFormat(undefined, {
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
});
const clockFormat = new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit" });
const numberFormat = new Intl.NumberFormat();

function escape(value: string): string {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function icon(name: string): string {
  return `<i class="ph ph-${name}" aria-hidden="true"></i>`;
}

function button(action: string, label: string, options: ButtonOptions = {}): string {
  return `<button type="button" data-action="${escape(action)}"
    class="team-button${options.primary ? " team-button-primary" : ""}"
    ${options.disabled ? "disabled" : ""}
    ${options.id ? `data-id="${escape(options.id)}"` : ""}
    ${options.title ? `title="${escape(options.title)}"` : ""}>
    ${options.icon ? icon(options.icon) : ""}<span>${escape(label)}</span></button>`;
}

function sidebar(): string {
  const pages = [
    ["house", "模型总览"],
    ["user", "模型版本管理"],
    ["clipboard-text", "训练任务"],
    ["chart-bar", "数据集管理"],
    ["cube", "服务与识别监控"],
    ["list-bullets", "模型发布与审核"],
    ["calendar-blank", "运行日志"],
  ] as const;
  return `<aside class="team-sidebar" aria-label="运营工作台">
    <div class="team-brand"><a href="/account" aria-label="声伴账号">
      <img src="/assets/brand/logo.png" width="144" height="54" alt="声伴" /></a>
      <p class="team-brand-caption"><span>运营工作台</span></p></div>
    <nav class="team-navigation" aria-label="运营页面"><ul>
      ${pages
        .map(
          ([symbol, label]) => `<li><button type="button" disabled title="当前不可用">
            ${icon(symbol)}<span>${label}</span></button></li>`,
        )
        .join("")}
      <li><a href="#team-members" aria-current="page">${icon("user")}<span>权限与成员</span></a></li>
    </ul></nav>
    <a class="team-account" href="/account">${icon("arrow-circle-left")}<span>返回账号</span>
      <span class="team-sr-only" data-team="account"></span></a></aside>`;
}

function createView(root: HTMLElement): TeamElements {
  root.innerHTML = `<div class="team-shell">
    <a class="team-skip" href="#team-main">跳至成员管理</a>${sidebar()}
    <main class="team-main" id="team-main" tabindex="-1">
      <header class="team-page-heading"><div class="team-heading-copy">
        <h1>权限与成员</h1><p>管理团队访问范围，所有变更均可追溯。</p></div>
        <div class="team-heading-tools"><div class="team-organization-controls">
          <label class="team-organization" for="team-org">${icon("buildings")}
            <span class="team-sr-only">当前机构</span>
            <select id="team-org" data-action="select-org"></select>${icon("caret-down")}</label>
          <span class="team-testing" data-team="testing" hidden>本机测试</span>
          <button type="button" class="team-more-organizations" data-action="more-organizations"
            data-team="more" hidden>更多机构</button></div>
          <div class="team-heading-actions">
            ${button("audit", "查看变更记录", { icon: "receipt" })}
            ${button("invite", "邀请成员", { primary: true, icon: "plus" })}
          </div></div></header>
      <section class="team-metrics" data-team="metrics" aria-label="当前机构成员统计"></section>
      <div data-team="notice" class="team-notice" hidden></div>
      <section class="team-panel" id="team-members" data-team="panel" aria-label="机构成员管理">
        <div data-team="access" class="team-state" hidden></div>
        <div data-team="content">
          <div class="team-tabs" aria-label="成员与邀请">
            <button type="button" id="team-tab-members" data-action="tab-members"
              aria-controls="team-results">机构成员</button>
            <button type="button" id="team-tab-invitations" data-action="tab-invitations"
              aria-controls="team-results">待接受邀请</button></div>
          <div class="team-filters" role="search" aria-label="搜索及筛选成员与邀请">
            <label class="team-query" for="team-query">${icon("magnifying-glass")}
              <span class="team-sr-only">搜索姓名或角色</span>
              <input id="team-query" type="search" placeholder="搜索姓名 / 角色"
                autocomplete="off" enterkeyhint="search" /></label>
            <label class="team-select-field" for="team-role"><span>角色</span>
              <select id="team-role" aria-label="筛选角色"></select>${icon("caret-down")}</label>
            <label class="team-select-field" for="team-status"><span>状态</span>
              <select id="team-status" aria-label="筛选状态"></select>${icon("caret-down")}</label>
            ${button("refresh", "刷新", { icon: "arrows-clockwise" })}</div>
          <div id="team-results" class="team-results" data-team="table"></div>
          <footer class="team-panel-footer" data-team="footer"></footer>
        </div></section>
      <p class="team-invitation-note">${icon("info")}<span>邀请需对方验证并接受后生效。</span></p>
    </main></div>`;
  const required = <T extends HTMLElement>(selector: string): T => {
    const element = root.querySelector<T>(selector);
    if (!element) throw new Error(`成员视图缺少元素：${selector}`);
    return element;
  };
  const elements: TeamElements = {
    shell: required(".team-shell"),
    org: required("#team-org"),
    query: required("#team-query"),
    role: required("#team-role"),
    status: required("#team-status"),
    content: required('[data-team="content"]'),
    access: required('[data-team="access"]'),
    table: required('[data-team="table"]'),
    footer: required('[data-team="footer"]'),
    notice: required('[data-team="notice"]'),
    metrics: required('[data-team="metrics"]'),
    testing: required('[data-team="testing"]'),
    account: required('[data-team="account"]'),
    more: required('[data-team="more"]'),
    panel: required('[data-team="panel"]'),
  };
  views.set(root, elements);
  return elements;
}

function options(
  select: HTMLSelectElement,
  entries: readonly (readonly [string, string])[],
  value: string,
  emptyLabel: string,
): void {
  const items = [["", emptyLabel], ...entries];
  if (value && !entries.some(([key]) => key === value)) items.push([value, "当前选择暂不可用"]);
  const changed =
    select.options.length !== items.length ||
    items.some(([key, label], index) => {
      const current = select.options.item(index);
      return current?.value !== key || current?.textContent !== label;
    });
  if (changed) {
    select.replaceChildren(
      ...items.map(([key = "", label = ""]) => {
        const option = document.createElement("option");
        option.value = key;
        option.textContent = label;
        return option;
      }),
    );
  }
  select.value = value;
}

function metrics(state: TeamViewState, available: boolean): string {
  const summary = available ? state.summary : null;
  const values: readonly (readonly [string, string, number | null])[] = [
    ["users", "有效成员", summary?.effectiveMemberCount ?? null],
    [
      "code",
      "算法研发",
      summary?.roleCounts.find((item) => item.role === "algorithm")?.count ?? null,
    ],
    [
      "database",
      "数据标注",
      summary?.roleCounts.find((item) => item.role === "annotator")?.count ?? null,
    ],
    [
      "headset",
      "运营支持",
      summary?.roleCounts.find((item) => item.role === "support")?.count ?? null,
    ],
  ];
  return values
    .map(
      ([symbol, label, count]) => `<article class="team-metric">
        <span class="team-metric-icon">${icon(symbol)}</span><div>
          <h2>${label}</h2><p class="team-metric-value" aria-label="${label}：${
            count === null ? "暂未获取" : numberFormat.format(count)
          }">${count === null ? "—" : numberFormat.format(count)}</p></div></article>`,
    )
    .join("");
}

function time(value: string): string {
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return '<span class="team-muted">日期暂不可用</span>';
  return `<time datetime="${escape(value)}" title="${escape(date.toLocaleString())}">
    ${escape(dateFormat.format(date))}<span class="team-time-clock">
      ${escape(clockFormat.format(date))}<span class="team-sr-only">（本地时间）</span></span></time>`;
}

function resources(ids: readonly string[], orgId: string): string {
  const otherCount = ids.filter((id) => id !== orgId).length;
  const own = ids.includes(orgId);
  const label =
    [own ? "本机构成员管理" : "", otherCount ? `已分配 ${otherCount} 项资源` : ""]
      .filter(Boolean)
      .join("、") || "未分配资源";
  const detail = ids.length ? `资源标识：${ids.join("、")}` : "未分配资源";
  return `<span class="team-resource" tabindex="0" title="${escape(detail)}">
    ${escape(label)}<span class="team-sr-only">，${escape(detail)}</span></span>`;
}

function memberRow(member: Member, state: TeamViewState): string {
  const current = member.userId === state.actor?.userId;
  const editable = member.status === "active" || member.status === "suspended";
  const actions = editable
    ? `${button("edit-member", "修改权限", { id: member.membershipId, disabled: state.busy || !state.permissions.update })}
      ${button("toggle-member", member.status === "active" ? "停用" : "恢复", {
        id: member.membershipId,
        disabled: state.busy || !state.permissions.update,
      })}`
    : `<span class="team-muted">${member.status === "expired" ? "已过期" : "等待验证接受"}</span>`;
  return `<tr data-id="${escape(member.membershipId)}"><th scope="row">
    <div class="team-member-identity"><span class="team-member-symbol">${icon("user")}</span>
      <span class="team-member-name">${escape(member.displayName)}
        ${current ? '<span class="team-current-account">当前账号</span>' : ""}</span></div></th>
    <td>${roles[member.role]}</td><td>${resources(member.resources, member.orgId)}</td>
    <td>${time(member.expiresAt)}</td>
    <td><span class="team-status team-status-${member.status}">
      ${memberStatuses[member.status]}</span></td>
    <td><div class="team-row-actions">${actions}</div></td></tr>`;
}

function invitationRow(invitation: MemberInvitation, state: TeamViewState): string {
  let action = '<span class="team-muted">暂无可用操作</span>';
  if (invitation.status === "invited") {
    action = button("revoke-invitation", "撤销邀请", {
      id: invitation.invitationId,
      disabled: state.busy || !state.permissions.invite,
    });
  } else if (invitation.status === "expired" || invitation.status === "revoked") {
    action = button("reinvite", "重新邀请", {
      id: invitation.invitationId,
      disabled: state.busy || !state.permissions.invite,
    });
  } else if (invitation.membershipId) {
    action = button("show-member", "查看成员", {
      id: invitation.membershipId,
      disabled: state.busy,
    });
  }
  return `<tr data-invitation-id="${escape(invitation.invitationId)}"><th scope="row">
    <div class="team-member-identity"><span class="team-member-symbol">${icon("user")}</span>
      <span class="team-member-name">${escape(invitation.name)}</span></div></th>
    <td>${roles[invitation.role]}</td>
    <td>${resources(invitation.resourceIds, invitation.targetId)}</td>
    <td><dl class="team-invitation-dates"><div><dt>邀请截止</dt>
      <dd>${time(invitation.expiresAt)}</dd></div>
      <div><dt>成员期限</dt><dd>${time(invitation.memberExpiresAt)}</dd></div></dl></td>
    <td><span class="team-status team-status-${invitation.status}">
      ${invitationStatuses[invitation.status]}</span></td>
    <td><div class="team-row-actions">${action}</div></td></tr>`;
}

function empty(state: TeamViewState): string {
  const invitations = state.tab === "invitations";
  const filtered = Boolean(state.filters.q || state.filters.role || state.filters.status);
  return `<div class="team-empty" role="status">
    ${icon(filtered ? "magnifying-glass" : invitations ? "envelope-open" : "users")}
    <h2>${filtered ? "没有符合筛选条件的结果" : invitations ? "暂无邀请记录" : "暂无机构成员"}</h2>
    <p>${
      filtered
        ? "请调整搜索内容、角色或状态后重试。"
        : invitations
          ? "发出邀请后，可在这里查看接受情况及有效期限。"
          : "邀请成员加入，共同管理机构的工作。"
    }</p><div class="team-state-actions">
      ${button("refresh", "重新查询", { disabled: state.busy, icon: "arrows-clockwise" })}
      ${!filtered ? button("invite", "邀请成员", { primary: true, disabled: state.busy }) : ""}
    </div></div>`;
}

function table(state: TeamViewState, organization: string): string {
  const invitations = state.tab === "invitations";
  const rows = invitations
    ? state.invitations.map((invitation) => invitationRow(invitation, state))
    : state.members.map((member) => memberRow(member, state));
  return `<div class="team-table-region" tabindex="0" role="region" aria-label="${
    invitations ? "邀请清单" : "成员清单"
  }，可横向滚动"><table class="team-table${invitations ? " team-table-invitations" : ""}">
    <caption class="team-sr-only">${escape(organization)}的${invitations ? "邀请记录" : "机构成员"}</caption>
    <colgroup><col class="team-col-name" /><col class="team-col-role" />
      <col class="team-col-resources" /><col class="team-col-expiry" />
      <col class="team-col-status" /><col class="team-col-actions" /></colgroup>
    <thead><tr><th scope="col">姓名</th><th scope="col">角色</th><th scope="col">资源范围</th>
      <th scope="col">${invitations ? "邀请与成员期限" : "有效期"}</th><th scope="col">状态</th>
      <th scope="col">操作</th></tr></thead><tbody>${rows.join("")}</tbody>
  </table></div>${rows.length ? "" : empty(state)}`;
}

function footer(state: TeamViewState): string {
  const invitations = state.tab === "invitations";
  const count = invitations ? state.invitations.length : state.members.length;
  const total =
    !invitations && state.summary
      ? `共 ${numberFormat.format(state.summary.totalMemberCount)} 名成员 · `
      : "";
  return `<p class="team-result-count">${total}本页 ${numberFormat.format(count)} ${
    invitations ? "条邀请" : "名成员"
  }${state.paging.next ? '<span class="team-sr-only">，仍有后续结果</span>' : ""}</p>
    <nav class="team-pagination" aria-label="结果分页">
      ${button("previous", "上一页", {
        icon: "caret-left",
        disabled: state.busy || !state.paging.previous,
        title: state.paging.previous ? "查看上一页" : "暂无上一页",
      })}<span class="team-current-page" aria-current="page" aria-label="第 ${state.paging.page} 页">
        ${numberFormat.format(state.paging.page)}</span>
      ${button("next", "下一页", {
        icon: "caret-right",
        disabled: state.busy || !state.paging.next,
        title: state.paging.next ? "查看下一页" : "暂无下一页",
      })}</nav>`;
}

function access(state: TeamViewState): string {
  const loading = state.phase === "loading";
  const signedOut = state.phase === "signedOut";
  const failed = state.phase === "error";
  const title = loading
    ? "正在读取机构与成员"
    : signedOut
      ? "请先登录账号"
      : failed
        ? "暂时无法读取成员资料"
        : state.organizations.length
          ? "请选择可用的机构"
          : "暂无可用机构";
  const description = loading
    ? "正在获取当前账号可管理的机构和成员，请稍候。"
    : signedOut
      ? "登录后可查看有权管理的机构成员与邀请。"
      : failed
        ? "请重试，或返回账号确认当前登录状态。"
        : state.organizations.length
          ? "在页面上方选择机构后，查看对应的成员与邀请。"
          : "当前账号尚无可管理的机构，请刷新或返回账号查看。";
  return `<div role="${failed ? "alert" : "status"}" class="team-state-message">
    <span class="team-state-icon${loading ? " team-loading-icon" : ""}">
      ${icon(
        loading ? "circle-notch" : signedOut ? "sign-in" : failed ? "warning-circle" : "buildings",
      )}</span>
    <h2>${title}</h2><p>${description}</p></div><div class="team-state-actions">
      ${
        signedOut
          ? button("login", "登录账号", { primary: true, icon: "sign-in" })
          : button("refresh", loading ? "重新读取" : "重试", {
              primary: true,
              disabled: state.busy,
              icon: "arrows-clockwise",
            })
      }
      ${
        state.moreOrganizations && !signedOut
          ? button("more-organizations", "加载更多机构", { disabled: state.busy })
          : ""
      }
      <a class="team-button" href="/account">${loading ? "取消并返回账号" : "返回账号"}</a></div>`;
}

export function renderTeam(root: HTMLElement, state: TeamViewState): void {
  const previous = views.get(root);
  const elements = previous && root.contains(previous.shell) ? previous : createView(root);
  const organization = state.organizations.find((item) => item.orgId === state.selectedOrgId);
  const available = state.phase === "ready" && Boolean(organization);
  const showFilters = state.phase !== "signedOut" && Boolean(organization);
  const active = document.activeElement;
  const focusedAction =
    active instanceof HTMLElement && elements.table.contains(active)
      ? { action: active.dataset.action, id: active.dataset.id }
      : null;
  const region = elements.table.querySelector<HTMLElement>(".team-table-region");
  const scrollLeft = region?.scrollLeft ?? 0;
  options(
    elements.org,
    state.organizations.map((item) => [item.orgId, item.name] as const),
    state.selectedOrgId ?? "",
    state.organizations.length ? "请选择机构" : "暂无可用机构",
  );
  elements.org.disabled = state.phase === "signedOut" || state.busy;
  elements.org.title = organization?.name ?? "请选择可用的机构";
  elements.testing.hidden = state.actor?.localTesting !== true;
  elements.account.textContent = state.actor ? `：${state.actor.displayName}` : "";
  elements.more.hidden = !state.moreOrganizations || state.phase === "signedOut";
  elements.more.disabled = state.busy;
  elements.metrics.innerHTML = metrics(state, available);
  elements.notice.hidden = state.notice === null;
  elements.notice.dataset.kind = state.notice?.kind ?? "info";
  elements.notice.setAttribute("role", state.notice?.kind === "error" ? "alert" : "status");
  elements.notice.innerHTML = state.notice
    ? `${icon(state.notice.kind === "error" ? "warning-circle" : "info")}
      <p>${escape(state.notice.message)}</p>`
    : "";
  elements.content.hidden = !showFilters;
  elements.access.hidden = showFilters;
  elements.access.innerHTML = showFilters ? "" : access(state);
  elements.panel.setAttribute("aria-busy", String(state.busy || state.phase === "loading"));
  for (const action of ["audit", "invite"]) {
    const control = elements.shell.querySelector<HTMLButtonElement>(
      `.team-heading-actions [data-action="${action}"]`,
    );
    if (control)
      control.disabled =
        !available || state.busy || !state.permissions[action === "audit" ? "audit" : "invite"];
  }
  if (active !== elements.query && elements.query.value !== state.filters.q) {
    elements.query.value = state.filters.q;
  }
  elements.query.disabled = !showFilters;
  options(elements.role, Object.entries(roles), state.filters.role, "全部角色");
  options(
    elements.status,
    Object.entries(state.tab === "members" ? memberStatuses : invitationStatuses),
    state.filters.status,
    "全部状态",
  );
  elements.role.disabled = !available || state.busy;
  elements.status.disabled = !available || state.busy;
  for (const tab of ["members", "invitations"] as const) {
    const control = elements.shell.querySelector<HTMLButtonElement>(`#team-tab-${tab}`);
    if (control) {
      control.setAttribute("aria-pressed", String(state.tab === tab));
      control.disabled = !available || state.busy;
    }
  }
  const refresh = elements.shell.querySelector<HTMLButtonElement>(
    '.team-filters [data-action="refresh"]',
  );
  if (refresh) refresh.disabled = !available || state.busy;
  elements.table.innerHTML = available
    ? table(state, organization?.name ?? "")
    : showFilters
      ? `<div class="team-state">${access(state)}</div>`
      : "";
  elements.footer.innerHTML = available ? footer(state) : "";
  const nextRegion = elements.table.querySelector<HTMLElement>(".team-table-region");
  if (nextRegion) nextRegion.scrollLeft = scrollLeft;
  if (focusedAction?.action && focusedAction.id) {
    const target = Array.from(
      elements.table.querySelectorAll<HTMLButtonElement>("button[data-action][data-id]"),
    ).find(
      (control) =>
        control.dataset.action === focusedAction.action && control.dataset.id === focusedAction.id,
    );
    if (target && !target.disabled) target.focus({ preventScroll: true });
  } else if (active === region) {
    nextRegion?.focus({ preventScroll: true });
  }
}
