import "@fontsource-variable/noto-sans-sc";
import "@phosphor-icons/web/duotone/style.css";
import "../../plans/style.css";
import "../shared.css";
import "./style.css";
import { AccountError, restoreSession } from "../../account/api.ts";
import type { IdentityResponse, Membership } from "../../account/contracts.ts";
import { watchOfflineInvalidation } from "../../child-context/offline-access.ts";
import { isUuid, sameId } from "../../grants/api/primitives.ts";
import { periodFor, type Period } from "../../parent-overview/contracts.ts";
import { datesFromSearch, type DateEntry } from "../../parent-trends/dates.ts";
import { PlanError } from "../../plans/api.ts";
import { readGroups, readMetrics } from "./api.ts";
import type { Groups } from "./contracts.ts";
import { DateDialog } from "./date-dialog.ts";
import { OverviewView } from "./view.ts";

type SelectionId = string | null | undefined;

interface Selection {
  readonly orgId: SelectionId;
  readonly groupId: SelectionId;
  readonly dates: DateEntry;
}

function id(parameters: URLSearchParams, key: "orgId" | "groupId"): SelectionId {
  const values = parameters.getAll(key);
  if (values.length === 0) return null;
  return values.length === 1 && isUuid(values[0]) ? values[0].toLowerCase() : undefined;
}

function locationSelection(): Selection {
  const parameters = new URLSearchParams(location.search);
  return {
    orgId: id(parameters, "orgId"),
    groupId: id(parameters, "groupId"),
    dates: datesFromSearch(location.search),
  };
}

function collaborationMemberships(identity: IdentityResponse): readonly Membership[] {
  const now = Date.parse(identity.meta.serverTime);
  if (
    identity.data.status !== "active" ||
    identity.data.roles.includes("child") ||
    Date.parse(identity.meta.sessionExpiresAt) <= now
  )
    return [];
  const eligible = identity.data.memberships.filter(
    (member) =>
      (member.role === "collaborator" || member.role === "teacher") &&
      member.status === "active" &&
      sameId(member.userId, identity.data.userId) &&
      isUuid(member.orgId) &&
      Date.parse(member.expiresAt) > now,
  );
  return [...new Map(eligible.map((member) => [member.orgId.toLowerCase(), member])).values()];
}

const view = new OverviewView();
let directory: Groups | null = null;
let selection = locationSelection();
let request: AbortController | null = null;
let expiry: ReturnType<typeof setTimeout> | undefined;

function currentGroup(groups: Groups): SelectionId {
  const requested = selection.groupId;
  return typeof requested === "string"
    ? groups.groups.find(({ groupId }) => sameId(groupId, requested))?.groupId
    : requested;
}

function currentPeriod(groups: Groups): Period | null {
  const { range } = selection.dates;
  if (!range) return null;
  return range.kind === "custom"
    ? { start: range.start, end: range.end, timezone: groups.timezone }
    : periodFor(30, groups.today, groups.timezone);
}

function begin(message: string): AbortSignal {
  request?.abort();
  request = new AbortController();
  view.clearResults();
  view.status(message);
  return request.signal;
}

function clearScope(): void {
  directory = null;
  window.clearTimeout(expiry);
  dateDialog.close();
  view.clearScope();
}

function failed(error: unknown, signal: AbortSignal): void {
  if (signal.aborted) return;
  const status = error instanceof AccountError || error instanceof PlanError ? error.status : 0;
  view.clearResults();
  if (status === 401) {
    clearScope();
    view.showOrganizations([], null, "登录");
    view.status("请登录后查看机构数据。", true);
  } else if (status === 403 || status === 404) {
    clearScope();
    view.status("当前机构或班组无法读取，请重新核对访问权限。", true);
  } else if (status === 422 && directory) {
    view.status("无法查询所选统计周期，请调整日期。", true);
  } else {
    view.status("暂时无法读取协同总览，请重试。", true);
  }
}

async function queryMetrics(signal: AbortSignal, push: boolean): Promise<void> {
  if (!directory) return;
  const groupId = currentGroup(directory);
  const period = currentPeriod(directory);
  view.showPeriod(period);
  if (groupId === undefined || period === null) {
    view.setLinks(null);
    view.status(
      groupId === undefined
        ? "链接中的班组无法读取，请选择可查看的班组。"
        : (selection.dates.issue?.message ?? "请核对统计日期。"),
    );
    return;
  }
  const { orgId } = directory;
  const parameters = new URLSearchParams({ orgId });
  if (groupId !== null) parameters.set("groupId", groupId);
  parameters.set("start", period.start);
  parameters.set("end", period.end);
  const url = `/collaboration?${parameters}`;
  if (`${location.pathname}${location.search}` !== url) {
    if (push) history.pushState(null, "", url);
    else history.replaceState(null, "", url);
  }
  view.setLinks(parameters);
  const data = await readMetrics(orgId, groupId, period, signal);
  signal.throwIfAborted();
  view.showResults(data);
  view.status(data.authorizedChildCount === 0 ? "当前范围暂无授权查看训练进度的儿童。" : "");
}

async function open(): Promise<void> {
  const signal = begin("正在核对账号和机构…");
  clearScope();
  selection = locationSelection();
  try {
    const identity = await restoreSession(AbortSignal.any([signal, AbortSignal.timeout(15_000)]));
    signal.throwIfAborted();
    const members = collaborationMemberships(identity);
    const requested = selection.orgId;
    const member =
      requested === null && members.length === 1
        ? members[0]
        : members.find((candidate) => requested && sameId(candidate.orgId, requested));
    view.showOrganizations(members, member?.orgId ?? null, identity.data.displayName);
    if (!member) {
      view.status(
        members.length === 0
          ? "当前账号没有可查看的协同机构。"
          : requested === null
            ? "请选择要查看的机构。"
            : "链接中的机构无法读取，请重新选择。",
      );
      return;
    }
    const expiresAt = Math.min(
      Date.parse(member.expiresAt),
      Date.parse(identity.meta.sessionExpiresAt),
    );
    const lifetime = expiresAt - Date.parse(identity.meta.serverTime);
    expiry = setTimeout(() => void open(), Math.min(lifetime, 2_147_483_647));
    const groups = await readGroups(member.orgId, signal);
    signal.throwIfAborted();
    directory = groups;
    view.showGroups(groups, member.role, currentGroup(groups));
    view.status("正在读取当前范围的统计…");
    await queryMetrics(signal, false);
  } catch (error) {
    failed(error, signal);
  }
}

function refresh(): void {
  const signal = begin("正在读取当前范围的统计…");
  void queryMetrics(signal, true).catch((error: unknown) => failed(error, signal));
}

const dateDialog = new DateDialog(view.chooseDates, (dates) => {
  selection = { ...selection, dates: { range: { kind: "custom", ...dates } } };
  refresh();
});

view.chooseDates.addEventListener("click", () => {
  if (!directory) return;
  const { dates } = selection;
  if (dates.range === null) dateDialog.show(dates, directory.timezone, dates.issue);
  else {
    const period = currentPeriod(directory);
    if (period) dateDialog.show(period, directory.timezone);
  }
});

view.organizations.addEventListener("change", () => {
  const orgId = view.organizations.value;
  if (!isUuid(orgId)) return;
  const parameters = new URLSearchParams({ orgId });
  const { range } = selection.dates;
  if (range?.kind === "custom") {
    parameters.set("start", range.start);
    parameters.set("end", range.end);
  }
  history.pushState(null, "", `/collaboration?${parameters}`);
  void open();
});

view.groupChoices.addEventListener("change", (event) => {
  const input = event.target;
  if (!(input instanceof HTMLInputElement) || !input.checked || !directory) return;
  if (input.value && !directory.groups.some(({ groupId }) => groupId === input.value)) return;
  selection = { ...selection, groupId: input.value || null };
  refresh();
});

view.retry.addEventListener("click", () => void open());
window.addEventListener("popstate", () => void open());
window.addEventListener("pagehide", () => {
  request?.abort();
  clearScope();
  view.clearResults();
  view.showOrganizations([], null, "账号");
});
window.addEventListener("pageshow", (event) => {
  if (event.persisted) void open();
});
watchOfflineInvalidation(() => void open());
void open();
