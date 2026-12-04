import "@fontsource-variable/noto-sans-sc";
import "@phosphor-icons/web/duotone/style.css";
import "@phosphor-icons/web/bold/style.css";
import "../plans/style.css";
import "../therapist-assessments/style.css";
import "../parent-trends/chart.css";
import "./style.css";
import "../professional-reports/export/style.css";
import type { Membership } from "../account/contracts.ts";
import { watchOfflineInvalidation } from "../child-context/offline-access.ts";
import { childrenPath, readAddress } from "../collaboration/children/routes.ts";
import { isUuid, sameId } from "../grants/api/primitives.ts";
import { PlanError } from "../plans/api.ts";
import { control, statusText, workspacePath } from "../plans/navigation.ts";
import type { ReportVersion } from "../professional-reports/contracts.ts";
import { readIdentity } from "../therapist-assessments/access.ts";
import { ReportDetail } from "./detail.ts";
import { ReportHistory } from "./history.ts";
import { readSelection, reportLocation, reportPath } from "./routes.ts";
import type { ReportLocation } from "./routes.ts";
import { canManage, lostReportAccess, reportChildren, reportOrganizations } from "./scope.ts";
import type { ReportContext } from "./scope.ts";

const main = control("report-main", HTMLElement);
const subject = control("report-subject", HTMLElement);
const selectors = control("report-scope", HTMLElement);
const organizations = control("report-org", HTMLSelectElement);
const children = control("report-child", HTMLSelectElement);
const notice = control("report-notice", HTMLElement);
const retry = control("report-scope-retry", HTMLButtonElement);
const brand = control("report-brand", HTMLAnchorElement);
const home = control("report-home", HTMLAnchorElement);
const directory = control("report-directory", HTMLAnchorElement);
const assessments = control("report-assessments", HTMLAnchorElement);
const library = control("report-library-link", HTMLAnchorElement);
const back = control("report-back", HTMLAnchorElement);
const source = document.referrer ? new URL(document.referrer) : null;

let request: AbortController | null = null;
let expiry: ReturnType<typeof setTimeout> | undefined;
let organization: Membership | null = null;
let context: ReportContext | null = null;

const detail = new ReportDetail(updated, rejectAccess);
const history = new ReportHistory(rejectAccess);

function links(member: Membership | null, childId: string | null = null): void {
  const orgId = member?.orgId ?? null;
  const therapist = member?.role === "therapist";
  home.hidden = directory.hidden = assessments.hidden = !therapist;
  home.href = workspacePath("/therapist", childId, orgId);
  directory.href = workspacePath("/therapist/children", childId, orgId);
  assessments.href = workspacePath("/therapist/assessments", childId, orgId);
  library.href = reportPath({ orgId: orgId ?? undefined, childId: childId ?? undefined });
  brand.href = therapist ? home.href : "/account";
  back.href = brand.href;
  if (!source || source.origin !== location.origin || !childId || !orgId) return;
  if (source.pathname === "/collaboration/children") {
    try {
      const previous = readAddress(source.search);
      if (
        previous.childId &&
        previous.orgId &&
        sameId(previous.childId, childId) &&
        sameId(previous.orgId, orgId)
      ) {
        back.href = childrenPath(previous);
      }
    } catch {
      back.href = brand.href;
    }
    return;
  }
  if (source.pathname === "/therapist/reports") back.href = library.href;
  if (!therapist) return;
  if (source.pathname === "/therapist/children") back.href = directory.href;
  if (source.pathname === "/therapist/assessments") back.href = assessments.href;
  const sourceAssessment = source.searchParams.get("assessmentId");
  if (
    source.pathname === "/therapist/assessments/task" &&
    isUuid(sourceAssessment) &&
    sameId(source.searchParams.get("childId") ?? "", childId) &&
    sameId(source.searchParams.get("orgId") ?? "", orgId)
  ) {
    const query = new URLSearchParams({ orgId, childId, assessmentId: sourceAssessment });
    back.href = `/therapist/assessments/task?${query}`;
  }
}

function clear(): void {
  request?.abort();
  request = null;
  clearTimeout(expiry);
  organization = null;
  context = null;
  detail.clear();
  history.clear();
  subject.textContent = "";
  selectors.hidden = true;
  organizations.replaceChildren();
  children.replaceChildren();
  children.disabled = true;
  links(null);
}

function errorMessage(error: unknown): void {
  notice.textContent = statusText(error);
  retry.hidden = false;
}

function rejectAccess(error: unknown): boolean {
  if (!lostReportAccess(error) && !(error instanceof PlanError && error.status === 404))
    return false;
  clear();
  main.setAttribute("aria-busy", "false");
  errorMessage(error);
  return true;
}

function updated(active: ReportContext, report: ReportVersion): void {
  if (active.signal.aborted) return;
  const address =
    report.status === "signed"
      ? { reportVersionId: report.reportVersionId }
      : { reportId: report.reportId };
  window.history.replaceState(
    window.history.state,
    "",
    reportPath({ ...active.scope, ...address }),
  );
  history.show(active, report);
}

async function load(): Promise<void> {
  clear();
  const lookup = new AbortController();
  request = lookup;
  const { signal } = lookup;
  retry.hidden = true;
  notice.textContent = "正在核对机构和儿童授权…";
  main.setAttribute("aria-busy", "true");
  try {
    const address = reportLocation();
    const identity = await readIdentity(signal);
    const memberships = reportOrganizations(identity);
    if (!memberships.length) throw new PlanError("当前账号没有有效的机构报告权限。", 403);
    organizations.replaceChildren(
      new Option("选择机构", ""),
      ...memberships.map((item) => new Option(`机构 · ${item.orgId.slice(-8)}`, item.orgId)),
    );
    selectors.hidden = false;
    const orgId = address.orgId;
    const member = orgId
      ? memberships.find((item) => sameId(item.orgId, orgId))
      : memberships.length === 1
        ? memberships[0]
        : undefined;
    if (!member) {
      organizations.value = "";
      notice.textContent = orgId ? "当前账号在该机构没有报告权限。" : "请选择当前机构。";
      return;
    }
    organization = member;
    organizations.value = member.orgId;
    links(member);
    const allowed = await reportChildren(member.orgId, signal);
    children.replaceChildren(
      new Option("选择儿童", ""),
      ...allowed.map((child) => new Option(child.nickname, child.childId)),
    );
    children.disabled = !allowed.length;
    const now = Date.parse(identity.meta.serverTime);
    const expires = Math.min(
      Date.parse(member.expiresAt),
      Date.parse(identity.meta.sessionExpiresAt),
    );
    expiry = setTimeout(() => void load(), Math.min(expires - now, 2_147_483_647));
    const wantsDetail = address.reportId !== undefined || address.reportVersionId !== undefined;
    const childId =
      address.childId ?? (!wantsDetail && allowed.length === 1 ? allowed[0]?.childId : undefined);
    const child = allowed.find((item) => childId && sameId(item.childId, childId));
    if (!child) {
      notice.textContent = childId
        ? "当前机构没有该儿童的报告授权。"
        : allowed.length
          ? "请选择一名有报告授权的儿童。"
          : "当前机构暂无获得报告授权的儿童。";
      return;
    }
    children.value = child.childId;
    subject.textContent = `当前儿童 · ${child.nickname}`;
    links(member, child.childId);
    const scope = { orgId: member.orgId, childId: child.childId };
    if (!address.orgId || !address.childId) {
      window.history.replaceState(window.history.state, "", reportPath({ ...address, ...scope }));
    }
    const active = { identity, scope, child, signedOnly: !canManage(member, child), signal };
    context = active;
    notice.textContent = wantsDetail ? "正在读取选定报告…" : "";
    try {
      const report = await readSelection(active, address);
      signal.throwIfAborted();
      if (report) detail.show(active, report);
      history.show(active, report);
      notice.textContent = "";
    } catch (error) {
      if (signal.aborted) return;
      if (lostReportAccess(error)) {
        rejectAccess(error);
        return;
      }
      errorMessage(error);
      history.show(active, null);
    }
  } catch (error) {
    if (!signal.aborted) errorMessage(error);
  } finally {
    if (request === lookup) main.setAttribute("aria-busy", "false");
  }
}

function changeContext(address: ReportLocation): boolean {
  if (
    detail.needsLeaveWarning() &&
    !window.confirm("离开此儿童会清除当前页面尚未保存或核实的内容。继续切换？")
  )
    return false;
  window.history.pushState(null, "", reportPath(address));
  void load();
  return true;
}

organizations.addEventListener("change", () => {
  if (!changeContext({ orgId: organizations.value || undefined }))
    organizations.value = organization?.orgId ?? "";
});
children.addEventListener("change", () => {
  if (!changeContext({ orgId: organization?.orgId, childId: children.value || undefined }))
    children.value = context?.scope.childId ?? "";
});
retry.addEventListener("click", () => void load());
window.addEventListener("beforeunload", (event) => {
  if (!detail.needsLeaveWarning()) return;
  event.preventDefault();
  event.returnValue = true;
});
window.addEventListener("pagehide", clear);
window.addEventListener("pageshow", (event) => {
  if (event.persisted) void load();
});
window.addEventListener("popstate", () => void load());
watchOfflineInvalidation((childId) => {
  const selected = context?.scope.childId ?? new URLSearchParams(location.search).get("childId");
  if (childId !== null && selected && !sameId(childId, selected)) return;
  void load();
});
void load();
