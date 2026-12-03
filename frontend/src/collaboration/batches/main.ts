import "@fontsource-variable/noto-sans-sc";
import "@phosphor-icons/web/duotone/style.css";
import "../../plans/style.css";
import "../shared.css";
import "./style.css";
import { restoreSession } from "../../account/api.ts";
import { isUuid, sameId } from "../../grants/api/primitives.ts";
import { listPlans, PlanError } from "../../plans/api.ts";
import type { ChildSummary, Plan } from "../../plans/contracts.ts";
import { control, statusText, workspacePath } from "../../plans/navigation.ts";
import {
  readArchive,
  readChildren,
  readOrganization,
  responseStatus,
  staffOrganizations,
} from "../children/api.ts";
import {
  childrenPath,
  overviewPath,
  readAddress,
  type ChildrenAddress,
} from "../children/routes.ts";
import {
  historyPage,
  preview,
  readBatch,
  resume,
  submit,
  type Detail,
  type OperationBody,
  type Preview,
  type Summary,
} from "./api.ts";
import { BatchView, el, planLabel, renderPreview, showTasks } from "./view.ts";

const page = "/collaboration/batches";

interface Address extends ChildrenAddress {
  readonly batchId?: string | null;
}

interface Context {
  readonly orgId: string;
  readonly groupId: string | null;
  readonly csrf: string;
  readonly write: boolean;
  readonly therapist: boolean;
  readonly signal: AbortSignal;
}

interface Submission {
  readonly path: string;
  readonly body: OperationBody;
  readonly key: string;
}

interface Followup {
  readonly batch: Detail;
  readonly ids: readonly string[];
}

type Dialogue =
  | { readonly kind: "publish"; readonly preview: Preview }
  | (Followup & { readonly kind: "retry-date" | "withdraw" })
  | (Followup & { readonly kind: "retry"; readonly preview: Preview });

const view = new BatchView();
const children = new Map<string, ChildSummary>();
const history = new Map<string, Summary>();
const selectedTargets = new Set<string>();
const retryTargets = new Set<string>();
const withdrawTargets = new Set<string>();
let address: Address = { orgId: null };
let loading: AbortController | null = null;
let readingTemplate: AbortController | null = null;
let readingBatch: AbortController | null = null;
let expiry: ReturnType<typeof setTimeout> | undefined;
let polling: ReturnType<typeof setTimeout> | undefined;
let active: Context | null = null;
let childCursor: string | null = null;
let historyCursor: string | null = null;
let plans: readonly Plan[] = [];
let batch: Detail | null = null;
let dialogue: Dialogue | null = null;
let submission: Submission | null = null;
let working = false;

function readLocation(): Address {
  const values = new URLSearchParams(location.search).getAll("batchId");
  const [batchId] = values;
  if (values.length && (values.length !== 1 || !isUuid(batchId))) {
    throw new PlanError("链接中的批次编号无效。", 422);
  }
  return { ...readAddress(location.search), batchId: batchId?.toLowerCase() };
}

function setAddress(next: Address, write = true): void {
  address = next;
  const query = new URLSearchParams();
  if (next.orgId) query.set("orgId", next.orgId);
  if (next.groupId) query.set("groupId", next.groupId);
  if (next.childId) query.set("childId", next.childId);
  if (next.batchId) query.set("batchId", next.batchId);
  if (next.dates) {
    query.set("start", next.dates.start);
    query.set("end", next.dates.end);
  }
  const path = query.size ? `${page}?${query}` : page;
  if (write && path !== `${location.pathname}${location.search}`)
    window.history.replaceState(null, "", path);
  control("batches-nav", HTMLAnchorElement).href = path;
  control("batches-account", HTMLAnchorElement).href =
    `/account?${new URLSearchParams({ next: path })}`;
  control("batches-children", HTMLAnchorElement).href = childrenPath(next);
  for (const link of document.querySelectorAll<HTMLAnchorElement>("[data-overview]"))
    link.href = overviewPath(next);
}

function refreshButtons(): void {
  const available = Boolean(active?.write && !working && !submission);
  const pending = batch?.operations.some((item) => item.pending);
  view.preview.disabled = !available || !view.templateVersion.value;
  view.retry.disabled = !available || Boolean(pending) || retryTargets.size === 0;
  view.withdraw.disabled = !available || Boolean(pending) || withdrawTargets.size === 0;
  view.org.disabled = working;
  view.group.disabled = working || active === null;
  view.templateChild.disabled = working || children.size === 0;
  view.targetField.disabled = working;
  view.dialogConfirm.disabled = working;
  view.resend.hidden = !submission || working;
}

function closeDialogue(): void {
  dialogue = null;
  if (view.dialog.open) view.dialog.close();
  view.dialogMessage.textContent = "";
  control("batches-dialog-body", HTMLElement).replaceChildren();
  view.dialogReason.value = view.dialogDate.value = "";
}

function clear(): void {
  loading?.abort();
  readingTemplate?.abort();
  readingBatch?.abort();
  clearTimeout(expiry);
  clearTimeout(polling);
  active = null;
  children.clear();
  history.clear();
  selectedTargets.clear();
  retryTargets.clear();
  withdrawTargets.clear();
  childCursor = historyCursor = null;
  plans = [];
  batch = null;
  working = false;
  submission = null;
  view.context.textContent = "";
  view.scope.hidden = view.content.hidden = view.detail.hidden = true;
  view.moreChildren.hidden =
    view.moreHistory.hidden =
    view.editor.hidden =
    view.reload.hidden =
      true;
  view.templateChild.replaceChildren();
  view.templateVersion.replaceChildren();
  view.template.replaceChildren();
  view.templateMessage.textContent = "";
  view.showTargets([], selectedTargets, false, refreshButtons);
  view.targetCount(0);
  view.showHistory([], null, (id) => void openBatch(id));
  view.clearResult("");
  closeDialogue();
  refreshButtons();
}

function failure(error: unknown): void {
  if (responseStatus(error) === 401) {
    clear();
    view.message.textContent = "会话已失效，请重新登录。";
    return;
  }
  view.message.textContent = statusText(error);
  view.reload.hidden = false;
}

function showDirectory(): void {
  const templateOptions = [...children.values()].filter(
    ({ scopes }) => scopes?.includes("plan.read") || scopes?.includes("plan.write"),
  );
  view.templateChild.replaceChildren(
    new Option("选择模板儿童", ""),
    ...templateOptions.map((child) => new Option(child.nickname, child.childId.toLowerCase())),
  );
  view.templateChild.value = address.childId ?? "";
  view.showTargets([...children.values()], selectedTargets, active?.write ?? false, () => {
    view.targetCount(selectedTargets.size);
    refreshButtons();
  });
  view.directoryMessage.textContent = children.size ? "" : "当前范围暂无授权儿童。";
  view.moreChildren.hidden = childCursor === null;
  refreshButtons();
}

async function loadChildren(context: Context, append = false): Promise<void> {
  view.moreChildren.disabled = true;
  view.directoryMessage.textContent = "正在读取授权儿童…";
  try {
    const cursor = append ? childCursor : null;
    const result = await readChildren(context.orgId, context.groupId, "", cursor, context.signal);
    context.signal.throwIfAborted();
    if (cursor && result.nextCursor === cursor)
      throw new PlanError("儿童目录返回了重复的分页位置。");
    for (const child of result.children) children.set(child.childId.toLowerCase(), child);
    childCursor = result.nextCursor;
    if (!append && address.childId && !children.has(address.childId)) {
      const child = await readArchive(
        { orgId: context.orgId, groupId: context.groupId, childId: address.childId },
        context.signal,
      ).catch((error: unknown) => {
        if ([403, 404].includes(responseStatus(error))) return null;
        throw error;
      });
      context.signal.throwIfAborted();
      if (child) children.set(child.childId.toLowerCase(), child);
      else view.templateMessage.textContent = "链接中的儿童在当前范围不可访问。";
    }
    showDirectory();
    if (!append && view.templateChild.value) void loadTemplate(view.templateChild.value, false);
  } catch (error) {
    if (!context.signal.aborted) {
      view.directoryMessage.textContent = statusText(error);
      failure(error);
    }
  } finally {
    if (active === context) view.moreChildren.disabled = false;
  }
}

async function loadTemplate(childId: string, update = true): Promise<void> {
  const context = active;
  if (!context) return;
  readingTemplate?.abort();
  const reader = new AbortController();
  readingTemplate = reader;
  const signal = AbortSignal.any([reader.signal, context.signal]);
  if (update) setAddress({ ...address, childId: childId || null });
  view.template.replaceChildren();
  view.templateVersion.replaceChildren();
  view.templateVersion.disabled = view.editor.hidden = true;
  plans = [];
  view.templateMessage.textContent = childId ? "正在读取真实计划版本…" : "请选择模板儿童。";
  refreshButtons();
  if (!childId) return;
  try {
    const response = await listPlans({ childId, organizationId: context.orgId }, signal);
    signal.throwIfAborted();
    plans = response.plans;
    view.templateVersion.replaceChildren(
      ...plans.map((plan) => new Option(planLabel(plan), plan.planVersionId)),
    );
    view.templateVersion.disabled = plans.length === 0;
    view.templateMessage.textContent = plans.length ? "" : "这名儿童尚无可作模板的计划版本。";
    view.editor.hidden = !(context.therapist && response.context.canEdit);
    view.editor.href = workspacePath("/therapist/plans", childId, context.orgId);
    showTemplate();
  } catch (error) {
    if (!signal.aborted) {
      view.templateMessage.textContent = statusText(error);
      if (responseStatus(error) === 401) failure(error);
    }
  }
}

function showTemplate(): void {
  const plan = plans.find((item) => item.planVersionId === view.templateVersion.value);
  view.template.replaceChildren(...(plan ? showTasks(plan) : []));
  refreshButtons();
}

async function loadHistory(context: Context, append = false): Promise<void> {
  view.moreHistory.disabled = true;
  view.historyMessage.textContent = "正在读取批次历史…";
  try {
    const position = append ? historyCursor : null;
    const result = await historyPage(context.orgId, context.groupId, position, context.signal);
    context.signal.throwIfAborted();
    if (!append) history.clear();
    for (const item of result.batches) history.set(item.batchId, item);
    historyCursor = result.next;
    view.showHistory([...history.values()], address.batchId ?? null, (id) => void openBatch(id));
    view.historyMessage.textContent = history.size ? "" : "当前范围暂无已提交的批次。";
    view.moreHistory.hidden = historyCursor === null;
  } catch (error) {
    if (!context.signal.aborted) {
      view.historyMessage.textContent = statusText(error);
      if (responseStatus(error) === 401) failure(error);
    }
  } finally {
    if (active === context) view.moreHistory.disabled = false;
  }
}

async function openBatch(batchId: string, replace = true): Promise<void> {
  const context = active;
  if (!context) return;
  readingBatch?.abort();
  clearTimeout(polling);
  const reader = new AbortController();
  readingBatch = reader;
  const signal = AbortSignal.any([reader.signal, context.signal]);
  if (replace) {
    batch = null;
    retryTargets.clear();
    withdrawTargets.clear();
    setAddress({ ...address, batchId });
    view.showHistory([...history.values()], batchId, (id) => void openBatch(id));
    view.detail.hidden = false;
    view.clearResult("正在核对批次回执…");
  }
  try {
    const value = await readBatch(context.orgId, batchId, signal);
    signal.throwIfAborted();
    if (context.groupId && value.groupId !== context.groupId) {
      throw new PlanError("此批次与当前班组不一致。", 403);
    }
    if (JSON.stringify(batch) !== JSON.stringify(value)) {
      batch = value;
      for (const childId of retryTargets) {
        if (!value.results.some((item) => item.childId === childId && item.status === "failed"))
          retryTargets.delete(childId);
      }
      for (const childId of withdrawTargets) {
        if (
          !value.results.some(
            (item) =>
              item.childId === childId &&
              item.publication &&
              (item.status === "published" || item.status === "withdrawal_failed"),
          )
        )
          withdrawTargets.delete(childId);
      }
      view.showBatch(
        value,
        retryTargets,
        withdrawTargets,
        context.write,
        refreshButtons,
        (id) => void continueBatch(id),
      );
      refreshButtons();
    }
    if (value.status === "processing") {
      polling = setTimeout(() => void openBatch(batchId, false), 3_000);
    }
  } catch (error) {
    if (!signal.aborted) {
      batch = null;
      view.clearResult(statusText(error));
      if (responseStatus(error) === 401) failure(error);
    }
  }
}

async function load(): Promise<void> {
  clear();
  const root = new AbortController();
  loading = root;
  const { signal } = root;
  view.message.textContent = "正在核对机构授权…";
  try {
    setAddress(readLocation(), false);
    const session = await restoreSession(signal);
    signal.throwIfAborted();
    const members = staffOrganizations(session).filter(
      (item) => item.actions.includes("plan.read") || item.actions.includes("plan.write"),
    );
    if (!members.length) throw new PlanError("当前账号没有可用的机构计划权限。", 403);
    const requested = address.orgId ?? (members.length === 1 ? members[0]?.orgId : undefined);
    const member = members.find((entry) => sameId(entry.orgId, requested ?? ""));
    view.org.replaceChildren(
      new Option("选择机构", ""),
      ...members.map((item) => new Option(`机构 · ${item.orgId.slice(-8)}`, item.orgId)),
    );
    view.org.value = member?.orgId ?? "";
    view.group.replaceChildren();
    view.scope.hidden = false;
    if (!member) {
      view.message.textContent = requested ? "当前账号无权访问指定机构。" : "请选择机构。";
      return;
    }
    const now = Date.parse(session.meta.serverTime);
    const remaining =
      Math.min(Date.parse(session.meta.sessionExpiresAt), Date.parse(member.expiresAt)) - now;
    expiry = setTimeout(() => void load(), Math.min(2_147_483_647, Math.max(0, remaining)));
    const org = await readOrganization(member.orgId, signal);
    signal.throwIfAborted();
    const name = view.org.selectedOptions[0];
    if (name) name.textContent = org.name;
    const groupId = address.groupId ?? null;
    const group = org.groups.find((item) => sameId(item.groupId, groupId ?? ""));
    view.group.replaceChildren(
      new Option("全部班组", ""),
      ...org.groups.map((item) => new Option(item.name, item.groupId.toLowerCase())),
    );
    if (groupId && !group) view.group.append(new Option("指定班组不可访问", groupId));
    view.group.disabled = false;
    view.group.value = groupId ?? "";
    view.context.textContent = group ? `${org.name} · ${group.name}` : org.name;
    if (groupId && !group) {
      view.message.textContent = "当前机构无法访问指定班组，请重新选择。";
      return;
    }
    const context: Context = {
      orgId: org.orgId,
      groupId,
      csrf: session.meta.csrfToken,
      write: member.actions.includes("plan.write"),
      therapist: member.role === "therapist",
      signal,
    };
    active = context;
    setAddress({ ...address, orgId: org.orgId });
    view.content.hidden = false;
    view.message.textContent = "";
    view.templateMessage.textContent = "请选择模板儿童。";
    void loadChildren(context);
    void loadHistory(context);
    if (address.batchId) void openBatch(address.batchId);
  } catch (error) {
    if (!signal.aborted) failure(error);
  }
}

function instant(input: HTMLInputElement): string | null {
  if (!input.value) return null;
  const date = new Date(input.value);
  if (!Number.isFinite(date.getTime())) throw new PlanError("请选择有效的生效时间。", 422);
  return date.toISOString();
}

function showDialogue(next: Dialogue): void {
  dialogue = next;
  const previewing = next.kind === "publish" || next.kind === "retry";
  control("batches-dialog-title", HTMLElement).textContent = {
    publish: "确认批量分发",
    "retry-date": "重新核对失败项",
    retry: "确认重试分发",
    withdraw: "撤回所选计划版本",
  }[next.kind];
  control("batches-reason-field", HTMLElement).hidden = next.kind !== "withdraw";
  control("batches-dialog-date-field", HTMLElement).hidden = previewing;
  view.dialogReason.required = next.kind === "withdraw";
  view.dialogDate.required = next.kind === "retry-date";
  view.dialogMessage.textContent = "";
  const body = control("batches-dialog-body", HTMLElement);
  if (previewing) {
    body.replaceChildren(renderPreview(next.preview));
    view.dialogConfirm.textContent = next.kind === "publish" ? "确认分发" : "确认重试";
  } else {
    const entries = next.batch.results.filter(
      (item) => item.childId && next.ids.includes(item.childId),
    );
    const list = el("ul");
    for (const item of entries) {
      list.append(
        el(
          "li",
          item.publication
            ? `${item.nickname} · 第 ${item.publication.version} 版`
            : (item.nickname ?? ""),
        ),
      );
    }
    const note =
      next.kind === "withdraw"
        ? "留空时立即申请撤回。后台核对后，仅撤回目标版本未来尚未开始的安排。"
        : "请选择新的生效时间，核对原模板及失败儿童的当前条件。";
    body.replaceChildren(el("p", note), list);
    view.dialogConfirm.textContent = next.kind === "withdraw" ? "确认撤回" : "读取重试预览";
  }
  if (!view.dialog.open) view.dialog.showModal();
}

async function preparePublish(): Promise<void> {
  const context = active;
  if (!context?.write || working || submission) return;
  if (!selectedTargets.size) {
    view.message.textContent = "请至少选择一位儿童。";
    return;
  }
  const version = view.templateVersion.value;
  const when = instant(view.effective);
  if (!version || !when) return;
  working = true;
  refreshButtons();
  try {
    const value = await preview(
      context,
      {
        templatePlanVersionId: version,
        targetChildIds: [...selectedTargets].sort(),
        groupId: context.groupId,
        effectiveAt: when,
      },
      crypto.randomUUID(),
    );
    context.signal.throwIfAborted();
    showDialogue({ kind: "publish", preview: value });
    view.message.textContent = "";
  } catch (error) {
    if (!context.signal.aborted) failure(error);
  } finally {
    if (active === context) {
      working = false;
      refreshButtons();
    }
  }
}

async function send(original: Submission): Promise<void> {
  const context = active;
  if (!context?.write || working) return;
  submission = original;
  working = true;
  refreshButtons();
  try {
    const result = await submit(context, original.path, original.body, original.key);
    context.signal.throwIfAborted();
    closeDialogue();
    selectedTargets.clear();
    showDirectory();
    view.targetCount(0);
    submission = null;
    view.message.textContent = "请求已受理，逐儿童回执会随实际处理更新。";
    void openBatch(result.batchId);
    void loadHistory(context);
  } catch (error) {
    if (context.signal.aborted) return;
    const status = responseStatus(error);
    if (status === 0 || status >= 500) {
      closeDialogue();
      view.message.textContent = "提交结果待核对，可使用原提交编号重试。";
    } else {
      submission = null;
      if (status === 401) failure(error);
      else if (view.dialog.open) view.dialogMessage.textContent = statusText(error);
      else failure(error);
    }
  } finally {
    if (active === context) {
      working = false;
      refreshButtons();
    }
  }
}

async function confirm(): Promise<void> {
  const context = active;
  const action = dialogue;
  if (!context?.write || !action || working || submission) return;
  if (action.kind === "retry-date") {
    const effectiveAt = instant(view.dialogDate);
    if (!effectiveAt) return;
    working = true;
    refreshButtons();
    try {
      const value = await preview(
        context,
        {
          childIds: action.ids,
          expectedRevision: action.batch.revision,
          effectiveAt,
        },
        crypto.randomUUID(),
        action.batch.batchId,
      );
      context.signal.throwIfAborted();
      showDialogue({ ...action, kind: "retry", preview: value });
    } catch (error) {
      if (!context.signal.aborted) {
        if (responseStatus(error) === 401) failure(error);
        else view.dialogMessage.textContent = statusText(error);
      }
    } finally {
      if (active === context) {
        working = false;
        refreshButtons();
      }
    }
    return;
  }
  const key = crypto.randomUUID();
  if (action.kind === "publish") {
    const value = action.preview;
    await send({
      path: "/plan-batches",
      key,
      body: {
        templatePlanVersionId: value.template.planVersionId,
        groupId: value.groupId,
        targetChildIds: value.targets.map((item) => item.childId),
        expectedRevisions: value.expectedRevisions,
        effectiveAt: value.effectiveAt,
        previewHash: value.previewHash,
      },
    });
    return;
  }
  const common = { childIds: action.ids, expectedRevision: action.batch.revision };
  const path = `/plan-batches/${action.batch.batchId}/${action.kind}`;
  if (action.kind === "retry") {
    await send({ path, key, body: { ...common, previewHash: action.preview.previewHash } });
  } else {
    const reason = view.dialogReason.value.trim();
    if (!reason) {
      view.dialogMessage.textContent = "请填写撤回原因。";
      return;
    }
    await send({ path, key, body: { ...common, reason, effectiveAt: instant(view.dialogDate) } });
  }
}

async function continueBatch(operationId: string): Promise<void> {
  const context = active;
  const batchId = batch?.batchId;
  if (!context?.write || !batchId || working || submission) return;
  working = true;
  refreshButtons();
  try {
    await resume(context, batchId, operationId);
    if (!context.signal.aborted && address.batchId === batchId) void openBatch(batchId, false);
  } catch (error) {
    if (!context.signal.aborted) failure(error);
  } finally {
    if (active === context) {
      working = false;
      refreshButtons();
    }
  }
}

view.org.addEventListener("change", () => {
  setAddress({ orgId: view.org.value || null, dates: address.dates });
  void load();
});
view.group.addEventListener("change", () => {
  setAddress({ ...address, groupId: view.group.value || null, childId: null, batchId: null });
  void load();
});
view.templateChild.addEventListener("change", () => void loadTemplate(view.templateChild.value));
view.templateVersion.addEventListener("change", showTemplate);
view.moreChildren.addEventListener("click", () => {
  if (active && childCursor) void loadChildren(active, true);
});
view.moreHistory.addEventListener("click", () => {
  if (active && historyCursor) void loadHistory(active, true);
});
view.reload.addEventListener("click", () => void load());
view.resend.addEventListener("click", () => {
  if (submission) void send(submission);
});
control("batches-refresh-result", HTMLButtonElement).addEventListener("click", () => {
  if (address.batchId) void openBatch(address.batchId, false);
});
control("batches-start", HTMLFormElement).addEventListener("submit", (event) => {
  event.preventDefault();
  void preparePublish().catch(failure);
});
view.retry.addEventListener("click", () => {
  if (batch && retryTargets.size)
    showDialogue({ kind: "retry-date", batch, ids: [...retryTargets] });
});
view.withdraw.addEventListener("click", () => {
  if (batch && withdrawTargets.size)
    showDialogue({ kind: "withdraw", batch, ids: [...withdrawTargets] });
});
control("batches-dialog-form", HTMLFormElement).addEventListener("submit", (event) => {
  event.preventDefault();
  void confirm().catch((error: unknown) => {
    view.dialogMessage.textContent = statusText(error);
  });
});
control("batches-dialog-cancel", HTMLButtonElement).addEventListener("click", () => {
  if (!working) closeDialogue();
});
view.dialog.addEventListener("cancel", (event) => {
  event.preventDefault();
  if (!working) closeDialogue();
});
window.addEventListener("pagehide", clear);
window.addEventListener("pageshow", (event) => {
  if (event.persisted) void load();
});
window.addEventListener("popstate", () => void load());
window.addEventListener("focus", () => {
  if (active && address.batchId && !working && !view.dialog.open)
    void openBatch(address.batchId, false);
});
void load();
