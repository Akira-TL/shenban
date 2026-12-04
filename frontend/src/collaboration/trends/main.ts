import "@fontsource-variable/noto-sans-sc";
import "@phosphor-icons/web/duotone/style.css";
import "../../plans/style.css";
import "../shared.css";
import "../overview/style.css";
import "./style.css";
import { AccountError, restoreSession } from "../../account/api.ts";
import type { IdentityResponse, Membership } from "../../account/contracts.ts";
import { watchOfflineInvalidation } from "../../child-context/offline-access.ts";
import { isUuid, sameId } from "../../grants/api/primitives.ts";
import { previousPeriod } from "../../parent-trends/dates.ts";
import { PlanError } from "../../plans/api.ts";
import { sameSession } from "../../plans/navigation.ts";
import { responseStatus } from "../children/api.ts";
import { readGroups, readMetrics } from "../overview/api.ts";
import type { Group, Groups } from "../overview/contracts.ts";
import { DateDialog } from "../overview/date-dialog.ts";
import { ExportDialog } from "./export-dialog.ts";
import {
  isMode,
  memberships,
  readSelection,
  relativeDates,
  selectedPeriod,
  trendsPath,
} from "./scope.ts";
import { TrendsView } from "./view.ts";

interface Context {
  readonly identity: IdentityResponse;
  readonly member: Membership;
  readonly directory: Groups;
}

const view = new TrendsView();
let selection = readSelection(location.search);
let context: Context | null = null;
let request: AbortController | null = null;
let expiry: ReturnType<typeof setTimeout> | undefined;

function group(directory: Groups): Group | null | undefined {
  const requested = selection.groupId;
  return typeof requested === "string"
    ? directory.groups.find(({ groupId }) => sameId(requested, groupId))
    : requested;
}

async function readIdentity(signal: AbortSignal): Promise<IdentityResponse> {
  const identity = await restoreSession(AbortSignal.any([signal, AbortSignal.timeout(15_000)]));
  signal.throwIfAborted();
  return identity;
}

async function csrfFor(scope: Context, signal: AbortSignal): Promise<string> {
  const identity = await readIdentity(signal);
  if (!sameSession(scope.identity, identity)) throw new AccountError("账号会话已变更。", 401);
  const member = memberships(identity).find(({ orgId }) => sameId(orgId, scope.member.orgId));
  if (
    !member ||
    member.membershipId !== scope.member.membershipId ||
    member.revision !== scope.member.revision
  ) {
    throw new PlanError("当前机构授权已变化，请重新读取。", 403);
  }
  return identity.meta.csrfToken;
}

function clearScope(): void {
  context = null;
  window.clearTimeout(expiry);
  dateDialog.close();
  view.clearScope();
}

function suspend(message: string): void {
  request?.abort();
  request = null;
  clearScope();
  view.clearResults();
  exportDialog.setTarget(null);
  view.showOrganizations([], null, "账号");
  view.status(message);
}

function sessionLost(): void {
  suspend("请登录后查看机构趋势。");
  view.showOrganizations([], null, "登录");
  view.status("请登录后查看机构趋势。", true);
}

function begin(message: string): AbortSignal {
  request?.abort();
  request = new AbortController();
  view.clearResults();
  exportDialog.setTarget(null);
  view.status(message);
  return request.signal;
}

function failed(error: unknown, signal: AbortSignal): void {
  if (signal.aborted) return;
  request?.abort();
  view.clearResults();
  const status = responseStatus(error);
  if (status === 401) {
    sessionLost();
  } else if (status === 403 || status === 404) {
    clearScope();
    view.status("当前机构或班组无法读取，请重新核对权限。", true);
  } else if (status === 422) {
    view.status("统计周期无法查询，请调整起止日期。", true);
  } else {
    view.status(
      status === 409 ? "授权范围已变化，请重新读取。" : "暂时无法读取趋势，请重试。",
      true,
    );
  }
}

async function queryMetrics(scope: Context, signal: AbortSignal, push = false): Promise<void> {
  const { directory } = scope;
  const selected = group(directory);
  const period = selectedPeriod(directory, selection);
  const { mode } = selection;
  view.showPeriod(period, mode);
  if (selected === undefined || !period) {
    view.setLinks(null, null, null, null);
    view.status(
      selected === undefined
        ? "链接中的班组无法读取，请选择可查看的班组。"
        : (selection.dates.issue?.message ?? "请核对统计日期。"),
    );
    return;
  }
  const { orgId, today } = directory;
  const groupId = selected?.groupId ?? null;
  const path = view.setLinks(orgId, groupId, period, mode);
  if (`${location.pathname}${location.search}` !== path) {
    if (push) history.pushState(null, "", path);
    else history.replaceState(history.state, "", path);
  }
  const comparison = mode === "compare" ? previousPeriod(period) : null;
  if (mode === "compare" && !comparison) {
    view.status("无法取得上一等长周期，请选择其他日期。");
    return;
  }
  const [current, previous] = await Promise.all([
    readMetrics(orgId, groupId, period, signal),
    comparison ? readMetrics(orgId, groupId, comparison, signal) : null,
  ]);
  signal.throwIfAborted();
  if (previous && previous.authorizedChildCount !== current.authorizedChildCount) {
    throw new PlanError("可查看的儿童范围已变化，请重新读取。", 409);
  }
  exportDialog.setTarget({
    organizationName: directory.name,
    groupName: selected?.name ?? "全部班组",
    current,
    previous,
    csrf: (currentSignal) => csrfFor(scope, currentSignal),
  });
  view.show(current, previous, today);
  view.status(current.authorizedChildCount === 0 ? "当前范围暂无授权查看训练进度的儿童。" : "");
}

async function open(): Promise<void> {
  const signal = begin("正在核对账号和机构…");
  clearScope();
  selection = readSelection(location.search);
  try {
    const started = performance.now();
    const identity = await readIdentity(signal);
    const options = memberships(identity);
    const requested = selection.orgId;
    const member =
      requested === null && options.length === 1
        ? options[0]
        : options.find(({ orgId }) => requested && sameId(orgId, requested));
    view.showOrganizations(options, member?.orgId ?? null, identity.data.displayName);
    if (!member) {
      const message =
        options.length === 0
          ? "当前账号没有可查看的协同机构。"
          : requested === null
            ? "请选择要查看的机构。"
            : "链接中的机构无法读取，请重新选择。";
      view.status(message);
      return;
    }
    const end = Math.min(Date.parse(member.expiresAt), Date.parse(identity.meta.sessionExpiresAt));
    const lifetime = end - Date.parse(identity.meta.serverTime) - (performance.now() - started);
    if (lifetime <= 0) throw new AccountError("账号会话已到期。", 401);
    expiry = setTimeout(() => void open(), Math.min(lifetime, 2_147_483_647));
    const directory = await readGroups(member.orgId, signal);
    signal.throwIfAborted();
    context = { identity, member, directory };
    const selected = group(directory);
    view.showGroups(
      directory,
      member,
      selected === undefined ? undefined : (selected?.groupId ?? null),
    );
    view.status("正在读取当前范围的统计…");
    await queryMetrics(context, signal);
  } catch (error) {
    failed(error, signal);
  }
}

function refresh(): void {
  if (!context) return;
  const signal = begin("正在读取当前范围的统计…");
  void queryMetrics(context, signal, true).catch((error: unknown) => failed(error, signal));
}

const dateDialog = new DateDialog(view.dates, (dates) => {
  selection = {
    ...selection,
    dates: { range: { kind: "custom", ...dates } },
    mode: selection.mode === "compare" ? "compare" : null,
  };
  refresh();
});
const exportDialog = new ExportDialog(view.exportButton, sessionLost, () => void open());

view.organizations.addEventListener("change", () => {
  const orgId = view.organizations.value;
  if (!isUuid(orgId)) return;
  const query = new URLSearchParams({ orgId });
  const { range } = selection.dates;
  if (range?.kind === "custom") {
    query.set("start", range.start);
    query.set("end", range.end);
  }
  if (selection.mode) query.set("view", selection.mode);
  history.pushState(null, "", `${trendsPath}?${query}`);
  void open();
});

view.groups.addEventListener("change", () => {
  if (!context) return;
  const { value } = view.groups;
  if (value && !context.directory.groups.some(({ groupId }) => groupId === value)) return;
  selection = { ...selection, groupId: value || null };
  refresh();
});

for (const button of view.modes) {
  button.addEventListener("click", () => {
    const mode = button.dataset.trendMode;
    if (!context || !isMode(mode)) return;
    const dates =
      mode === "compare"
        ? selection.dates
        : {
            range: { kind: "custom" as const, ...relativeDates(context.directory, mode) },
          };
    selection = { ...selection, mode, dates };
    refresh();
  });
}

view.dates.addEventListener("click", () => {
  if (!context) return;
  const { directory } = context;
  const period = selectedPeriod(directory, selection);
  if (period) dateDialog.show(period, directory.timezone);
  else if (selection.dates.range === null) {
    dateDialog.show(selection.dates, directory.timezone, selection.dates.issue);
  }
});

view.retry.addEventListener("click", () => void open());
window.addEventListener("popstate", () => void open());
window.addEventListener("offline", () => suspend("当前离线，联网后可重新读取。"));
window.addEventListener("online", () => {
  if (!document.hidden) void open();
});
window.addEventListener("pagehide", () => suspend("正在核对账号和机构…"));
window.addEventListener("pageshow", (event) => {
  if (event.persisted && !request) void open();
});
document.addEventListener("visibilitychange", () => {
  if (document.hidden) suspend("正在核对账号和机构…");
  else if (!request) void open();
});
watchOfflineInvalidation(() => {
  if (document.hidden) suspend("正在核对账号和机构…");
  else void open();
});
void open();
