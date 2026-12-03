import "@fontsource-variable/noto-sans-sc";
import "@phosphor-icons/web/duotone/style.css";
import "@phosphor-icons/web/bold/style.css";
import "../plans/style.css";
import "./style.css";
import { isUuid, sameId } from "../grants/api/primitives.ts";
import { PlanError } from "../plans/api.ts";
import type { ChildSummary } from "../plans/contracts.ts";
import { control, statusText, workspacePath } from "../plans/navigation.ts";
import { accessLost, assessmentChildren, assessmentOrganizations, readIdentity } from "./access.ts";
import { AssessmentActions } from "./actions.ts";
import type { Scope } from "./contracts.ts";
import type { IdentityResponse } from "../account/contracts.ts";

export function assessmentPath(orgId?: string, childId?: string): string {
  const params = new URLSearchParams();
  if (orgId) params.set("orgId", orgId);
  if (childId) params.set("childId", childId);
  return params.size ? `/therapist/assessments?${params}` : "/therapist/assessments";
}

export function assessmentTaskPath(scope: Scope, assessmentId: string): string {
  const query = new URLSearchParams({ orgId: scope.orgId, childId: scope.childId, assessmentId });
  return `/therapist/assessments/task?${query}`;
}

function identifier(key: "orgId" | "childId" | "assessmentId"): string | undefined {
  const values = new URLSearchParams(location.search).getAll(key);
  if (values.length === 0) return undefined;
  if (values.length !== 1 || !isUuid(values[0])) {
    throw new PlanError("链接中的机构、儿童或评估标识无效。", 422);
  }
  return values[0].toLowerCase();
}

export interface AssessmentContext {
  readonly scope: Scope;
  readonly child: ChildSummary;
  readonly actions: AssessmentActions;
  readonly signal: AbortSignal;
  readonly assessmentId: string | undefined;
  readonly rejectAccess: (error: unknown) => boolean;
}

interface Directory {
  readonly identity: IdentityResponse;
  readonly orgId: string;
  readonly children: readonly ChildSummary[];
}

interface Page {
  readonly clear: () => void;
  readonly show: (context: AssessmentContext) => void;
}

export function mountWorkspace(mode: "list" | "task", page: Page): void {
  const main = control("assessment-main", HTMLElement);
  const header = control("assessment-current", HTMLElement);
  const selectors = control("assessment-scope", HTMLElement);
  const organization = control("assessment-org", HTMLSelectElement);
  const picker = control("assessment-child", HTMLSelectElement);
  const notice = control("assessment-notice", HTMLElement);
  const retry = control("assessment-scope-retry", HTMLButtonElement);
  const back = control("assessment-back", HTMLAnchorElement);
  const home = control("assessment-home", HTMLAnchorElement);
  const childrenLink = control("assessment-directory", HTMLAnchorElement);
  const listLink = control("assessment-list-link", HTMLAnchorElement);
  const brand = control("assessment-brand", HTMLAnchorElement);
  const referrer = new URL(document.referrer || location.href);
  const fromDirectory =
    referrer.origin === location.origin && referrer.pathname === "/therapist/children";

  let directory: Directory | null = null;
  let lookup: AbortController | null = null;
  let active: AbortController | null = null;
  let expiry: ReturnType<typeof setTimeout> | undefined;

  function links(orgId?: string, childId?: string): void {
    home.href = workspacePath("/therapist", childId, orgId);
    brand.href = home.href;
    childrenLink.href = workspacePath("/therapist/children", childId, orgId);
    listLink.href = assessmentPath(orgId, childId);
    back.href = mode === "task" ? listLink.href : fromDirectory ? childrenLink.href : home.href;
  }

  function clearChild(): void {
    active?.abort();
    active = null;
    header.textContent = "";
    page.clear();
    links(directory?.orgId);
  }

  function reset(): void {
    lookup?.abort();
    lookup = null;
    clearTimeout(expiry);
    directory = null;
    clearChild();
    selectors.hidden = true;
    organization.replaceChildren();
    picker.replaceChildren();
    picker.disabled = true;
  }

  function showError(error: unknown): void {
    notice.textContent = statusText(error);
    retry.hidden = false;
  }

  function select(childId: string | undefined, assessmentId?: string): void {
    clearChild();
    const current = directory;
    if (!current) return;
    const child = current.children.find((item) => childId && sameId(item.childId, childId));
    picker.value = child?.childId ?? "";
    if (!child) {
      notice.textContent = childId
        ? "当前机构没有该儿童的评估授权。"
        : current.children.length
          ? "请选择一名有评估授权的儿童。"
          : "当前机构暂无获得评估授权的儿童。";
      return;
    }
    links(current.orgId, child.childId);
    if (mode === "task" && !assessmentId) {
      notice.textContent = "请从评估任务列表打开一条有效的评估任务。";
      return;
    }
    const request = new AbortController();
    active = request;
    const scope = { orgId: current.orgId, childId: child.childId };
    header.textContent = `当前儿童 · ${child.nickname}`;
    notice.textContent = "";
    page.show({
      scope,
      child,
      signal: request.signal,
      actions: new AssessmentActions(scope, current.identity, request.signal),
      assessmentId,
      rejectAccess(error) {
        if (request.signal.aborted || !accessLost(error)) return false;
        reset();
        showError(error);
        return true;
      },
    });
  }

  async function load(): Promise<void> {
    reset();
    const request = new AbortController();
    lookup = request;
    retry.hidden = true;
    notice.textContent = "正在核对机构和儿童授权…";
    main.setAttribute("aria-busy", "true");
    try {
      const identity = await readIdentity(request.signal);
      const memberships = assessmentOrganizations(identity);
      if (memberships.length === 0) throw new PlanError("当前账号没有有效的机构评估权限。", 403);
      organization.replaceChildren(
        new Option("选择机构", ""),
        ...memberships.map(
          (member) => new Option(`机构 · ${member.orgId.slice(-8)}`, member.orgId),
        ),
      );
      organization.value = "";
      selectors.hidden = false;
      const orgId = identifier("orgId");
      const member = orgId
        ? memberships.find((item) => sameId(item.orgId, orgId))
        : memberships.length === 1
          ? memberships[0]
          : undefined;
      if (!member) {
        notice.textContent = orgId ? "当前账号在该机构没有评估权限。" : "请先选择当前机构。";
        return;
      }
      organization.value = member.orgId;
      links(member.orgId);
      const children = await assessmentChildren(member.orgId, request.signal);
      directory = { identity, orgId: member.orgId, children };
      picker.replaceChildren(
        new Option("选择儿童", ""),
        ...children.map((child) => new Option(child.nickname, child.childId)),
      );
      picker.disabled = children.length === 0;
      const remaining =
        Math.min(Date.parse(member.expiresAt), Date.parse(identity.meta.sessionExpiresAt)) -
        Date.parse(identity.meta.serverTime);
      expiry = setTimeout(() => void load(), Math.min(Math.max(remaining, 0), 2_147_483_647));
      const childId = identifier("childId");
      const assessmentId = mode === "task" ? identifier("assessmentId") : undefined;
      const sameChild =
        childId ?? (mode === "list" && children.length === 1 ? children[0]?.childId : undefined);
      if (mode === "list" && sameChild && (!orgId || !childId))
        history.replaceState(history.state, "", assessmentPath(member.orgId, sameChild));
      select(sameChild, assessmentId);
    } catch (error) {
      if (!request.signal.aborted) showError(error);
    } finally {
      if (lookup === request) main.setAttribute("aria-busy", "false");
    }
  }

  organization.addEventListener("change", () => {
    const path = assessmentPath(organization.value || undefined);
    if (mode === "task") {
      reset();
      location.assign(path);
      return;
    }
    history.replaceState(history.state, "", path);
    void load();
  });
  picker.addEventListener("change", () => {
    if (!directory) return;
    const childId = picker.value || undefined;
    const path = assessmentPath(directory.orgId, childId);
    if (mode === "task") {
      reset();
      location.assign(path);
      return;
    }
    history.replaceState(history.state, "", path);
    select(childId);
  });
  retry.addEventListener("click", () => void load());
  window.addEventListener("pagehide", reset);
  window.addEventListener("pageshow", (event) => {
    if (event.persisted) void load();
  });
  window.addEventListener("popstate", () => void load());
  void load();
}
