import "@fontsource-variable/noto-sans-sc";
import "@phosphor-icons/web/duotone/style.css";
import "../../plans/style.css";
import "../shared.css";
import "./style.css";
import { AccountError, restoreSession } from "../../account/api.ts";
import type { IdentityResponse, Membership } from "../../account/contracts.ts";
import { isUuid, sameId } from "../../grants/api/primitives.ts";
import { PlanError } from "../../plans/api.ts";
import { control, sameSession, statusText } from "../../plans/navigation.ts";
import { childrenPath, overviewPath } from "../children/routes.ts";
import { isStatus, readContext, readTaskOperation, readTasks, statusLabels } from "./api.ts";
import type { Collaboration, Context, Scope, Status, TaskOperationReference } from "./api.ts";
import { closeEditor, openEditor, updateEditorContext } from "./editor.ts";
import { clearTaskOperation, pendingTaskOperations } from "./recovery.ts";
import {
  readTaskEntry,
  tasksPath,
  therapistReturn,
  type TaskAddress,
  type TaskIntent,
} from "./routes.ts";

const ui = {
  context: control("tasks-context", HTMLParagraphElement),
  account: control("tasks-account", HTMLAnchorElement),
  returnLink: control("tasks-return", HTMLAnchorElement),
  organizationField: control("tasks-organization-field", HTMLDivElement),
  organization: control("tasks-organization", HTMLSelectElement),
  message: control("tasks-message", HTMLParagraphElement),
  reload: control("tasks-reload", HTMLButtonElement),
  workspace: control("tasks-workspace", HTMLElement),
  query: control("tasks-search", HTMLInputElement),
  clearChild: control("tasks-clear-child", HTMLAnchorElement),
  create: control("tasks-create", HTMLButtonElement),
  listNotice: control("tasks-list-status", HTMLParagraphElement),
  rows: control("tasks-rows", HTMLTableSectionElement),
  more: control("tasks-more", HTMLButtonElement),
};
const recoveryActions = document.createElement("div");
recoveryActions.className = "tasks-actions";
recoveryActions.hidden = true;
ui.create.before(recoveryActions);

interface Active {
  readonly scope: Scope;
  readonly context: Context;
  readonly account: IdentityResponse;
}

let active: Active | null = null;
let boot: AbortController | null = null;
let read: AbortController | null = null;
let checkingRecovery = false;
let next: string | null = null;
let filter: Status | "" = "";
let rows = new Map<string, Collaboration>();
let expiry: ReturnType<typeof setTimeout> | undefined;
let typing: ReturnType<typeof setTimeout> | undefined;

function memberships(account: IdentityResponse): readonly Membership[] {
  const now = Date.parse(account.meta.serverTime);
  if (account.data.roles.includes("child") || Date.parse(account.meta.sessionExpiresAt) <= now)
    return [];
  return account.data.memberships.filter(
    (member) =>
      ["collaborator", "teacher", "therapist"].includes(member.role) &&
      member.actions.includes("collaboration.read") &&
      member.status === "active" &&
      isUuid(member.orgId) &&
      sameId(member.userId, account.data.userId) &&
      Date.parse(member.expiresAt) > now,
  );
}

function setLinks(address: TaskAddress, intent: TaskIntent | null = null): void {
  for (const link of document.querySelectorAll<HTMLAnchorElement>("[data-back-overview]"))
    link.href = overviewPath(address);
  control("task-nav-children", HTMLAnchorElement).href = childrenPath(address);
  control("task-nav-current", HTMLAnchorElement).href = tasksPath(address);
  const extras = new URLSearchParams();
  if (address.orgId) extras.set("orgId", address.orgId);
  if (address.groupId) extras.set("groupId", address.groupId);
  if (address.childId) extras.set("childId", address.childId);
  if (address.dates) {
    extras.set("start", address.dates.start);
    extras.set("end", address.dates.end);
  }
  control("task-nav-batches", HTMLAnchorElement).href = `/collaboration/batches?${extras}`;
  extras.delete("childId");
  control("task-nav-trends", HTMLAnchorElement).href = `/collaboration/trends?${extras}`;
  ui.account.href = `/account?${new URLSearchParams({ next: tasksPath(address, intent) })}`;
  const returnPath = therapistReturn(address);
  ui.returnLink.hidden = returnPath === null;
  ui.returnLink.href = returnPath ?? "/collaboration";
  ui.returnLink.textContent =
    address.from === "therapist-children" ? "返回儿童档案" : "返回康复师工作台";
  const inbox = control("tasks-notifications", HTMLAnchorElement);
  inbox.href = address.orgId
    ? `/collaboration/notifications?${new URLSearchParams({ orgId: address.orgId })}`
    : "/collaboration/notifications";
  ui.clearChild.href = tasksPath({
    ...address,
    childId: null,
    collaborationId: null,
    from: address.from === "therapist-children" ? null : (address.from ?? null),
  });
  ui.clearChild.hidden = !address.childId;
}

function stop(): void {
  boot?.abort();
  read?.abort();
  clearTimeout(expiry);
  clearTimeout(typing);
  closeEditor();
  active = null;
  checkingRecovery = false;
  renderRecovery();
  next = null;
  rows.clear();
  ui.rows.replaceChildren();
  ui.context.textContent = "";
  ui.organizationField.hidden = true;
  ui.organization.replaceChildren();
  ui.workspace.hidden = true;
  ui.more.hidden = true;
}

function inaccessible(error: unknown): void {
  stop();
  ui.message.textContent = statusText(error);
  ui.reload.hidden = false;
}

function outOfScope(error: unknown): boolean {
  return (
    (error instanceof PlanError || error instanceof AccountError) &&
    [401, 403, 404].includes(error.status)
  );
}

function saved(task: Collaboration): void {
  if (!active) return;
  ui.message.textContent = `已保存「${task.title}」。`;
  void loadRows(false);
}

function renderRecovery(): void {
  const scope = active?.scope;
  const operations = scope ? pendingTaskOperations(scope) : [];
  recoveryActions.replaceChildren();
  recoveryActions.hidden = operations.length === 0;
  if (!scope) return;
  for (const reference of operations) {
    const button = document.createElement("button");
    const kind = reference.collaborationId === null ? "新增" : "变更";
    const suffix = operations.length > 1 ? ` · ${reference.operationId.slice(-8)}` : "";
    button.type = "button";
    button.className = "plan-button";
    button.textContent = `核对原${kind}回执${suffix}`;
    button.disabled = checkingRecovery;
    button.addEventListener("click", () => void recover(scope, reference));
    recoveryActions.append(button);
  }
}

async function recover(scope: Scope, reference: TaskOperationReference): Promise<void> {
  const binding = active;
  const signal = boot?.signal;
  if (!binding || binding.scope !== scope || !signal || signal.aborted || checkingRecovery) return;
  const current = () => active?.scope === scope && !signal.aborted;
  const verifySession = async () => {
    const session = await restoreSession(AbortSignal.any([signal, AbortSignal.timeout(15_000)]));
    if (!sameSession(session, binding.account))
      throw new AccountError("会话已变化，请重新核对当前机构。", 401);
  };
  checkingRecovery = true;
  ui.message.textContent = "正在查询原事项回执…";
  renderRecovery();
  try {
    await verifySession();
    if (!current()) return;
    const task = await readTaskOperation(scope, reference, signal);
    if (!current()) return;
    await verifySession();
    if (!current()) return;
    clearTaskOperation(scope, reference);
    ui.message.textContent = `已核对「${task.title}」的原提交回执，提交版本 ${task.revision}。`;
    void loadRows(false);
  } catch (error) {
    if (!current()) return;
    if (
      (error instanceof AccountError && [401, 403].includes(error.status)) ||
      (error instanceof PlanError && error.status === 401)
    ) {
      inaccessible(error);
      return;
    }
    ui.message.textContent =
      error instanceof PlanError && error.status === 404
        ? "暂未查到原提交回执，结果仍待核对，可再次查询。"
        : statusText(error);
  } finally {
    if (current()) {
      checkingRecovery = false;
      renderRecovery();
    }
  }
}

function drawing(): void {
  if (!active) return;
  const context = active;
  const fragment = document.createDocumentFragment();
  for (const task of rows.values()) {
    const row = document.createElement("tr");
    const title = row.insertCell();
    title.textContent = task.title;
    const child = document.createElement("a");
    child.href = childrenPath({ ...context.scope, childId: task.childId });
    child.textContent = task.childName;
    row.insertCell().append(child);
    const owner = row.insertCell();
    owner.textContent = task.ownerName;
    if (task.ownerStatus !== "eligible") {
      const warning = document.createElement("small");
      warning.textContent = task.ownerStatus === "unknown" ? "权限待核实" : "负责人已失权";
      owner.append(warning);
    }
    const deadline = row.insertCell();
    deadline.textContent = task.deadline;
    if (task.overdue) {
      const overdue = document.createElement("small");
      overdue.textContent = "已超期";
      deadline.append(overdue);
    }
    row.insertCell().textContent = statusLabels[task.status];
    const action = document.createElement("button");
    action.type = "button";
    action.className = "plan-button";
    action.textContent = context.context.canWrite ? "处理与历史" : "详情与历史";
    action.setAttribute("aria-label", `查看${task.title}的详情与历史`);
    action.addEventListener("click", () =>
      openEditor(context.scope, context.context, task.collaborationId, saved, inaccessible),
    );
    row.insertCell().append(action);
    fragment.append(row);
  }
  ui.rows.replaceChildren(fragment);
  ui.listNotice.textContent = rows.size ? "" : "当前范围内没有符合筛选条件的事项。";
  ui.more.hidden = next === null;
}

async function loadRows(append: boolean): Promise<void> {
  const binding = active;
  if (!binding || (append && !next)) return;
  read?.abort();
  const controller = new AbortController();
  read = controller;
  if (!append) {
    next = null;
    rows = new Map();
    ui.rows.replaceChildren();
    ui.more.hidden = true;
  }
  ui.more.disabled = true;
  ui.listNotice.textContent = append ? "正在读取更多事项…" : "正在读取协同事项…";
  try {
    const q = ui.query.value.trim().normalize("NFC");
    if ([...q].length > 100) throw new PlanError("搜索词最多 100 字。", 422);
    const result = await readTasks(
      binding.scope,
      q,
      filter,
      append ? next : null,
      controller.signal,
    );
    if (controller.signal.aborted || binding !== active) return;
    for (const task of result.data) rows.set(task.collaborationId, task);
    next = result.cursor;
    drawing();
  } catch (error) {
    if (controller.signal.aborted || binding !== active) return;
    if (outOfScope(error)) inaccessible(error);
    else {
      ui.listNotice.textContent = statusText(error);
      ui.reload.hidden = false;
    }
  } finally {
    if (read === controller) ui.more.disabled = false;
  }
}

async function initialize(): Promise<void> {
  stop();
  setLinks({ orgId: null });
  ui.organizationField.hidden = true;
  ui.reload.hidden = true;
  ui.create.hidden = true;
  ui.message.textContent = "正在核对事项权限…";
  const controller = new AbortController();
  boot = controller;
  const { signal } = controller;
  try {
    const { address, intent } = readTaskEntry(location.search);
    setLinks(address, intent);
    const account = await restoreSession(signal);
    signal.throwIfAborted();
    const options = memberships(account);
    const picked = address.orgId
      ? options.find((member) => sameId(member.orgId, address.orgId ?? ""))
      : options.length === 1
        ? options[0]
        : undefined;
    if (options.length > 1) {
      ui.organization.replaceChildren(new Option("请选择机构", ""));
      for (const member of options) {
        const choice = new Option(`机构 ${member.orgId.slice(-8)}`, member.orgId);
        ui.organization.add(choice);
        void readContext({ orgId: member.orgId }, signal)
          .then((context) => {
            if (!signal.aborted) choice.textContent = context.name;
          })
          .catch(() => {});
      }
      ui.organization.value = picked?.orgId ?? "";
      ui.organizationField.hidden = false;
    }
    if (!picked) {
      ui.message.textContent =
        options.length && !address.orgId
          ? "请选择要处理事项的机构。"
          : "当前账号没有所选机构的事项读取权限。";
      return;
    }
    const scope: Scope = {
      ...address,
      orgId: picked.orgId,
      csrf: account.meta.csrfToken,
      userId: account.data.userId,
    };
    const context = await readContext(scope, signal);
    signal.throwIfAborted();
    if (intent) history.replaceState(history.state, "", tasksPath(scope));
    setLinks(scope);
    active = { scope, context, account };
    ui.context.textContent = context.child
      ? `${context.name} · ${context.child.nickname}`
      : context.name;
    ui.workspace.hidden = false;
    ui.create.hidden = !context.canWrite;
    ui.message.textContent = "";
    renderRecovery();
    const until = Math.min(Date.parse(account.meta.sessionExpiresAt), Date.parse(picked.expiresAt));
    const remaining = until - Date.parse(account.meta.serverTime);
    expiry = setTimeout(
      () => inaccessible(new PlanError("会话或机构资格已到期，请重新核对。", 401)),
      Math.min(Math.max(0, remaining), 2_147_480_000),
    );
    void loadRows(false);
    if (scope.collaborationId)
      openEditor(scope, context, scope.collaborationId, saved, inaccessible);
    else if (intent && context.canWrite && context.child)
      openEditor(scope, context, null, saved, inaccessible, intent);
    else if (intent === "transfer")
      ui.message.textContent = "当前账号可查看这名儿童的事项。转交需要事项写入权限。";
  } catch (error) {
    if (!signal.aborted) inaccessible(error);
  }
}

ui.create.addEventListener("click", () => {
  if (active?.context.canWrite) openEditor(active.scope, active.context, null, saved, inaccessible);
});
control("tasks-dialog", HTMLDialogElement).addEventListener("close", renderRecovery);
ui.organization.addEventListener("change", () => {
  if (isUuid(ui.organization.value)) location.assign(tasksPath({ orgId: ui.organization.value }));
});
ui.query.addEventListener("input", () => {
  read?.abort();
  clearTimeout(typing);
  next = null;
  ui.more.hidden = true;
  ui.rows.replaceChildren();
  ui.listNotice.textContent = "正在更新筛选条件…";
  typing = setTimeout(() => {
    void loadRows(false);
  }, 250);
});
for (const button of document.querySelectorAll<HTMLButtonElement>("[data-status]")) {
  button.addEventListener("click", () => {
    const nextFilter = button.dataset.status;
    if (nextFilter !== "" && !isStatus(nextFilter)) return;
    clearTimeout(typing);
    filter = nextFilter;
    for (const item of document.querySelectorAll<HTMLButtonElement>("[data-status]"))
      item.setAttribute("aria-pressed", String(item === button));
    void loadRows(false);
  });
}
ui.more.addEventListener("click", () => {
  void loadRows(true);
});
ui.reload.addEventListener("click", () => {
  void initialize();
});
window.addEventListener("pagehide", stop);
window.addEventListener("popstate", () => {
  void initialize();
});
window.addEventListener("pageshow", (event) => {
  if (event.persisted) void initialize();
});
window.addEventListener("focus", () => {
  const binding = active;
  const signal = boot?.signal;
  if (!binding || !signal || signal.aborted) return;
  void restoreSession(signal)
    .then(async (session) => {
      if (!sameSession(session, binding.account))
        throw new PlanError("会话已变化，请重新核对当前机构。", 401);
      const context = await readContext(binding.scope, signal);
      if (active !== binding || signal.aborted) return;
      active = { ...binding, context };
      updateEditorContext(binding.scope, context);
      ui.create.hidden = !context.canWrite;
      renderRecovery();
      await loadRows(false);
    })
    .catch((error: unknown) => {
      if (active === binding && outOfScope(error)) inaccessible(error);
    });
});

void initialize();
