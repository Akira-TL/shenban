import { roleNames } from "./contracts.ts";
import type { AccountState, IdentityResponse, Notice } from "./contracts.ts";
import { currentOrganizations } from "../plans/navigation.ts";
import { onboardingReturnPath } from "./return.ts";
import { collaborationEntry } from "./sharing/index.ts";

function required<T extends HTMLElement>(id: string, kind: new () => T): T {
  const element = document.getElementById(id);
  if (!(element instanceof kind)) throw new Error(`账号页面缺少必要元素：${id}`);
  return element;
}

export const controls = {
  form: required("login-form", HTMLFormElement),
  credential: required("credential", HTMLInputElement),
  retry: required("retry-session", HTMLButtonElement),
  refresh: required("refresh-identity", HTMLButtonElement),
  logout: required("logout-button", HTMLButtonElement),
};

const panels = {
  loading: required("account-loading", HTMLElement),
  login: required("account-login", HTMLElement),
  identity: required("account-identity", HTMLElement),
  unavailable: required("account-unavailable", HTMLElement),
  notice: required("account-notice", HTMLElement),
};

const personalTextIds = [
  "identity-title",
  "identity-status",
  "identity-user-id",
  "identity-verified",
  "session-expiry",
  "guardian-summary",
  "membership-summary",
] as const;

const personalListIds = [
  "identity-roles",
  "identity-capabilities",
  "guardian-children",
  "identity-memberships",
] as const;

function setText(id: string, value: string): void {
  required(id, HTMLElement).textContent = value;
}

function formatTime(value: string): string {
  return new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).format(new Date(value));
}

function statusName(status: string): string {
  switch (status) {
    case "active":
      return "有效";
    case "suspended":
      return "已停用";
    case "invited":
      return "待接受";
    case "pending":
      return "待确认";
    case "expired":
      return "已到期";
    case "revoked":
      return "已撤销";
    default:
      return "状态待核实";
  }
}

function capabilityName(capability: string): string {
  switch (capability) {
    case "child.workspace":
      return "儿童表达与练习";
    case "guardian.workspace":
      return "家长陪伴与管理";
    case "therapist.workspace":
      return "康复师工作台";
    case "collaboration.workspace":
      return "机构协同";
    case "operations.workspace":
      return "运营工作台";
    default:
      return "其他已授权功能";
  }
}

function listItem(text: string, code = false): HTMLLIElement {
  const item = document.createElement("li");
  const label = document.createElement(code ? "code" : "span");
  label.textContent = text;
  item.append(label);
  return item;
}

function showIdentity(session: IdentityResponse, enabled: boolean): void {
  const identity = session.data;
  setText("identity-title", identity.displayName);
  setText("identity-status", `账号状态：${statusName(identity.status)}`);
  setText("identity-user-id", identity.userId);
  setText(
    "identity-verified",
    identity.verifiedAt ? formatTime(identity.verifiedAt) : "尚未完成身份核验",
  );
  setText("session-expiry", `${formatTime(session.meta.sessionExpiresAt)}（本地时间）`);
  const home = required("account-guardian-home", HTMLAnchorElement);
  home.hidden = !(enabled && identity.status === "active" && identity.roles.includes("guardian"));
  const therapist = required("account-therapist-home", HTMLAnchorElement);
  therapist.hidden = !(
    enabled &&
    identity.status === "active" &&
    currentOrganizations(session).length > 0
  );
  const collaboration = required("account-collaboration-home", HTMLAnchorElement);
  const now = Date.parse(session.meta.serverTime);
  collaboration.hidden = !(
    enabled &&
    identity.status === "active" &&
    !identity.roles.includes("child") &&
    identity.memberships.some(
      (member) =>
        (member.role === "collaborator" || member.role === "teacher") &&
        member.status === "active" &&
        Date.parse(member.expiresAt) > now,
    )
  );
  const operations = required("account-operations-home", HTMLAnchorElement);
  const activeActions = new Set(
    identity.memberships
      .filter((member) => member.status === "active" && Date.parse(member.expiresAt) > now)
      .flatMap((member) => member.actions),
  );
  const operationsPaths = [
    ["ops.monitoring.read", "/ops"],
    ["ops.datasets.read", "/ops/datasets"],
    ["ops.training.read", "/ops/training"],
    ["ops.models.read", "/ops/model-versions"],
    ["ops.releases.read", "/ops/releases"],
    ["ops.logs.read", "/ops/logs"],
    ["members.read", "/ops/members"],
  ] as const;
  const operationsPath = operationsPaths.find(([required]) => activeActions.has(required))?.[1];
  operations.hidden = !(
    enabled &&
    identity.status === "active" &&
    !identity.roles.includes("child") &&
    operationsPath
  );
  if (operationsPath) operations.href = operationsPath;

  const roles = required("identity-roles", HTMLUListElement);
  roles.replaceChildren(...identity.roles.map((role) => listItem(roleNames[role])));
  required("roles-empty", HTMLElement).hidden = identity.roles.length > 0;
  const capabilities = required("identity-capabilities", HTMLUListElement);
  capabilities.replaceChildren(
    ...identity.capabilities.map((capability) => listItem(capabilityName(capability))),
  );
  required("capabilities-empty", HTMLElement).hidden = identity.capabilities.length > 0;

  setText(
    "guardian-summary",
    identity.guardianChildIds.length > 0
      ? `已关联 ${identity.guardianChildIds.length} 位儿童：`
      : "尚无监护儿童关联。账号角色不会自动建立监护关系。",
  );
  required("guardian-children", HTMLUListElement).replaceChildren(
    ...identity.guardianChildIds.map((childId) => listItem(childId, true)),
  );
  setText(
    "membership-summary",
    identity.memberships.length > 0
      ? `已关联 ${identity.memberships.length} 项机构成员关系：`
      : "尚无机构成员关系。",
  );
  const memberships = identity.memberships.map((membership) => {
    const item = listItem(`机构标识：${membership.orgId}`, true);
    const description = document.createElement("p");
    description.textContent = `${roleNames[membership.role]} · ${statusName(membership.status)}`;
    const expiry = document.createElement("p");
    expiry.textContent = `到期时间：${formatTime(membership.expiresAt)}（本地时间）`;
    item.append(description, expiry);
    const sharing = collaborationEntry(session, membership, enabled);
    if (sharing) item.append(sharing);
    return item;
  });
  required("identity-memberships", HTMLUListElement).replaceChildren(...memberships);
}

function showNotice(notice: Notice | null): void {
  panels.notice.hidden = notice === null;
  panels.notice.dataset.tone = notice?.tone ?? "info";
  panels.notice.setAttribute("role", notice?.tone === "error" ? "alert" : "status");
  setText("notice-message", notice?.message ?? "");
  const request = required("notice-request", HTMLElement);
  request.hidden = !notice?.requestId;
  request.textContent = notice?.requestId ? `请求标识：${notice.requestId}` : "";
  const retry = required("notice-retry", HTMLElement);
  const retryAt = notice?.retryAt;
  retry.hidden = !retryAt || retryAt <= Date.now();
  retry.textContent = retryAt ? `请在 ${formatTime(new Date(retryAt).toISOString())} 后重试。` : "";
  const icon = notice?.tone === "success" ? "ph-check-circle" : "ph-info";
  required("notice-icon", HTMLElement).className = `ph-duotone ${icon}`;

  controls.credential.setAttribute("aria-invalid", String(notice?.credentialError === true));
  const fieldError = required("credential-error", HTMLElement);
  fieldError.hidden = notice?.credentialError !== true;
  fieldError.textContent = notice?.credentialError ? notice.message : "";
}

function setButton(id: string, icon: string, label: string, loading: boolean): void {
  required(`${id}-icon`, HTMLElement).className = loading
    ? "ph-duotone ph-circle-notch spinner"
    : `ph-duotone ${icon}`;
  setText(`${id}-label`, label);
}

function showReturn(state: AccountState): void {
  const returnPath = onboardingReturnPath(window.location.search);
  const destination = returnPath ?? "/";
  const labels: Readonly<Record<string, string>> = {
    "/children": "返回孩子管理",
    "/team": "返回权限与成员",
    "/invitations/accept": "返回接受邀请",
    "/family": "返回家庭与授权",
    "/parent": "返回家长首页",
    "/parent/me": "返回我的",
    "/parent/training": "返回训练计划",
    "/parent/messages": "返回消息",
    "/training": "返回训练中心",
    "/therapist": "返回康复师工作台",
    "/therapist/children": "返回儿童档案",
    "/therapist/plans": "返回康复训练计划",
    "/collaboration": "返回协同总览",
    "/collaboration/children": "返回协同儿童详情",
    "/onboarding": "返回引导",
    "/": "返回表达",
  };
  const label = labels[destination.split("?", 1)[0] ?? "/"] ?? "返回表达";
  required("account-back", HTMLAnchorElement).href = destination;
  setText("account-back-label", label);
  const unavailableBack = required("unavailable-back", HTMLAnchorElement);
  unavailableBack.href = destination;
  unavailableBack.textContent = label;
  setText(
    "account-description",
    returnPath
      ? `登录后可点击“${label}”，继续先前的操作。`
      : "在这里登录，查看属于你的身份与能力。",
  );
  setText(
    "companion-description",
    returnPath
      ? `登录后点击“${label}”，继续先前的操作。`
      : "返回表达入口，继续录音、核对文字，或直接打字。",
  );
  setText("account-continue-label", label);
  required("account-continue-icon", HTMLElement).className = returnPath
    ? "ph-duotone ph-arrow-right"
    : "ph-duotone ph-chat-circle-text";
  const continuation = required("account-continue", HTMLAnchorElement);
  const enabled = returnPath === null || state.phase === "signedIn";
  if (enabled) {
    continuation.href = destination;
    continuation.removeAttribute("aria-disabled");
    continuation.removeAttribute("tabindex");
  } else {
    continuation.removeAttribute("href");
    continuation.setAttribute("aria-disabled", "true");
    continuation.tabIndex = -1;
  }
}

export function renderAccount(state: AccountState, focus = false): void {
  const busy = ["restoring", "signingIn", "refreshing", "signingOut"].includes(state.phase);
  const coolingDown = state.notice?.retryAt ? state.notice.retryAt > Date.now() : false;
  required("account-workspace", HTMLElement).setAttribute("aria-busy", String(busy));
  panels.loading.hidden = state.phase !== "restoring";
  panels.login.hidden = state.phase !== "signedOut" && state.phase !== "signingIn";
  panels.unavailable.hidden = state.phase !== "unavailable";
  panels.identity.hidden = !("session" in state);
  showReturn(state);
  controls.credential.disabled = busy;
  required("login-button", HTMLButtonElement).disabled = busy || coolingDown;
  controls.retry.disabled = busy || coolingDown;
  controls.refresh.disabled = busy || coolingDown;
  controls.logout.disabled = busy || coolingDown;
  setButton(
    "login",
    "ph-sign-in",
    state.phase === "signingIn" ? "正在登录…" : "登录",
    state.phase === "signingIn",
  );
  setButton(
    "refresh",
    "ph-arrow-clockwise",
    state.phase === "refreshing" ? "正在读取…" : "重新读取账号",
    state.phase === "refreshing",
  );
  setButton(
    "logout",
    "ph-sign-out",
    state.phase === "signingOut" ? "正在退出…" : "退出登录",
    state.phase === "signingOut",
  );
  setText(
    "account-operation",
    state.phase === "signingOut"
      ? "正在请求服务端撤销当前会话…"
      : state.phase === "refreshing"
        ? "正在核对最新身份与权限…"
        : "",
  );
  if ("session" in state) {
    showIdentity(state.session, !busy && !document.hidden);
  } else {
    for (const id of personalTextIds) setText(id, "");
    for (const id of personalListIds) required(id, HTMLUListElement).replaceChildren();
  }
  showNotice(state.notice);
  if (focus) {
    const target = state.notice
      ? panels.notice
      : required(state.phase === "signedIn" ? "identity-title" : "login-title", HTMLElement);
    target.focus({ preventScroll: true });
  }
}
