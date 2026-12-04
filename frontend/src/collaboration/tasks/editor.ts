import { roleNames } from "../../account/contracts.ts";
import { isUuid, sameId } from "../../grants/api/primitives.ts";
import { PlanError } from "../../plans/api.ts";
import { isDay } from "../../plans/contracts.ts";
import { control, statusText } from "../../plans/navigation.ts";
import {
  createTask,
  isStatus,
  readAssignee,
  readAssignees,
  readChildren,
  readContext,
  readHistory,
  readTask,
  statusLabels,
  updateTask,
} from "./api.ts";
import { clearTaskOperation, rememberTaskOperation } from "./recovery.ts";
import type { TaskIntent } from "./routes.ts";
import type {
  Change,
  Collaboration,
  Context,
  Create,
  Scope,
  State,
  Status,
  Update,
} from "./api.ts";

const ui = {
  dialog: control("tasks-dialog", HTMLDialogElement),
  heading: control("tasks-dialog-heading", HTMLHeadingElement),
  context: control("tasks-dialog-context", HTMLParagraphElement),
  notice: control("tasks-dialog-status", HTMLParagraphElement),
  close: control("tasks-close-dialog", HTMLButtonElement),
  detail: control("tasks-detail", HTMLDivElement),
  form: control("tasks-form", HTMLFormElement),
  titleField: control("tasks-title-field", HTMLLabelElement),
  title: control("tasks-title", HTMLInputElement),
  childField: control("tasks-child-field", HTMLDivElement),
  child: control("tasks-child", HTMLSelectElement),
  moreChildren: control("tasks-more-children", HTMLButtonElement),
  owner: control("tasks-owner", HTMLSelectElement),
  moreOwners: control("tasks-more-owners", HTMLButtonElement),
  ownerNotice: control("tasks-owner-status", HTMLParagraphElement),
  deadline: control("tasks-deadline", HTMLInputElement),
  noteField: control("tasks-note-field", HTMLLabelElement),
  noteLabel: control("tasks-note-label", HTMLSpanElement),
  note: control("tasks-note", HTMLTextAreaElement),
  updateFields: control("tasks-update-fields", HTMLDivElement),
  status: control("tasks-status", HTMLSelectElement),
  resultField: control("tasks-result-field", HTMLLabelElement),
  result: control("tasks-result", HTMLTextAreaElement),
  reason: control("tasks-reason", HTMLTextAreaElement),
  save: control("tasks-save", HTMLButtonElement),
  sync: control("tasks-sync-revision", HTMLButtonElement),
  historySection: control("tasks-history-section", HTMLElement),
  history: control("tasks-history", HTMLOListElement),
  historyNotice: control("tasks-history-status", HTMLParagraphElement),
  moreHistory: control("tasks-more-history", HTMLButtonElement),
};

const transitions: Record<Status, readonly Status[]> = {
  open: ["open", "in_progress"],
  in_progress: ["in_progress", "closed"],
  closed: ["closed", "open"],
};

interface UpdateDraft {
  readonly deadline?: string;
  readonly status?: Status;
  readonly result?: string;
  readonly reason: string;
}

type PendingWrite = {
  readonly childId: string;
  readonly key: string;
} & ({ readonly id: null; readonly body: Create } | { readonly id: string; readonly body: Update });

let editor: {
  readonly scope: Scope;
  readonly close: () => void;
  readonly updateContext: (context: Context) => void;
} | null = null;

function element<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  text?: string,
): HTMLElementTagNameMap[K] {
  const result = document.createElement(tag);
  if (text !== undefined) result.textContent = text;
  return result;
}

function clean(value: string, maximum: number, label: string): string {
  const text = value.trim().normalize("NFC");
  if ([...text].length > maximum) throw new PlanError(`${label}最多 ${maximum} 字。`, 422);
  return text;
}

function snapshot(title: string, state: State): HTMLDivElement {
  const output = element("div");
  output.append(
    element("h4", title),
    element("p", `负责人 ${state.ownerName}`),
    element("p", `截止日期 ${state.deadline}`),
    element("p", statusLabels[state.status]),
  );
  if (state.result) output.append(element("p", `处理结果：${state.result}`));
  return output;
}

function historyItem(change: Change, timezone: string): HTMLLIElement {
  const item = element("li");
  const stamp = element(
    "time",
    new Intl.DateTimeFormat("zh-CN", {
      dateStyle: "medium",
      timeStyle: "short",
      timeZone: timezone,
    }).format(new Date(change.occurredAt)),
  );
  stamp.dateTime = change.occurredAt;
  item.append(element("h4", `${change.actorName} · 版本 ${change.revision}`), stamp);
  const values = element("div");
  values.className = "tasks-snapshots";
  if (change.before) values.append(snapshot("变更前", change.before));
  values.append(snapshot(change.before ? "变更后" : "创建时", change.after));
  item.append(values);
  if (change.changeReason) item.append(element("p", `变更原因：${change.changeReason}`));
  return item;
}

export function closeEditor(): void {
  editor?.close();
}

export function updateEditorContext(scope: Scope, context: Context): void {
  if (editor?.scope === scope) editor.updateContext(context);
}

export function openEditor(
  scope: Scope,
  initialContext: Context,
  id: string | null,
  saved: (task: Collaboration) => void,
  lost: (error: unknown) => void,
  intent: TaskIntent | null = null,
): void {
  let context = initialContext;
  const transfer = intent === "transfer";
  if (editor || (transfer && (id !== null || !context.canWrite || !context.child))) return;
  const lifetime = new AbortController();
  const { signal } = lifetime;
  const opener = document.activeElement;
  let current: Collaboration | null = null;
  let busy = false;
  let childCursor: string | null = null;
  let ownerCursor: string | null = null;
  let historyCursor: string | null = null;
  let ownersRequest: AbortController | null = null;
  let historyRequest: AbortController | null = null;
  let loadingChildren = false;
  let pending: PendingWrite | null = null;
  let needsReview = false;
  let ownerChoice: string | undefined;
  let dirty = false;
  const newTask = id === null;
  ui.form.reset();
  ui.form.hidden = true;
  ui.detail.hidden = true;
  ui.detail.replaceChildren();
  ui.history.replaceChildren();
  ui.historySection.hidden = newTask;
  ui.historyNotice.textContent = "";
  ui.moreHistory.hidden = true;
  ui.sync.hidden = true;
  ui.close.disabled = false;
  ui.heading.textContent = transfer ? "转交协同事项" : newTask ? "新增协同事项" : "事项详情";
  ui.context.textContent = context.name;
  ui.notice.textContent = newTask ? "" : "正在读取事项…";
  ui.titleField.hidden = !newTask;
  ui.title.required = newTask;
  ui.childField.hidden = !newTask;
  ui.child.disabled = !newTask || Boolean(context.child);
  ui.noteField.hidden = !newTask;
  ui.noteLabel.textContent = transfer ? "转交原因" : "事项说明";
  ui.note.required = transfer;
  ui.save.textContent = transfer ? "保存转交事项" : "保存事项";
  ui.updateFields.hidden = newTask;
  ui.owner.replaceChildren(new Option("请先选择关联儿童", ""));
  ui.ownerNotice.textContent = "";
  ui.owner.disabled = true;
  ui.deadline.min = newTask ? context.today : "";
  ui.moreChildren.hidden = true;
  ui.moreOwners.hidden = true;
  editor = { scope, close, updateContext };
  ui.dialog.addEventListener(
    "close",
    () => {
      if (!ui.dialog.open) close();
    },
    { signal },
  );
  ui.dialog.addEventListener(
    "cancel",
    (event) => {
      event.preventDefault();
      requestClose();
    },
    { signal },
  );
  window.addEventListener(
    "beforeunload",
    (event) => {
      if (ui.dialog.open && (dirty || pending) && !busy) event.preventDefault();
    },
    { signal },
  );
  ui.close.addEventListener("click", requestClose, { signal });
  ui.dialog.showModal();
  ui.heading.focus();

  function close(): void {
    if (signal.aborted) return;
    editor = null;
    lifetime.abort();
    pending = current = null;
    if (ui.dialog.open) ui.dialog.close();
    ui.form.reset();
    ui.form.hidden = true;
    for (const select of [ui.child, ui.owner, ui.status]) select.replaceChildren();
    ui.detail.replaceChildren();
    ui.history.replaceChildren();
    for (const text of [ui.heading, ui.context, ui.notice, ui.ownerNotice, ui.historyNotice])
      text.textContent = "";
    if (opener instanceof HTMLElement && opener.isConnected) opener.focus();
  }

  function requestClose(): void {
    if (busy) return;
    if (pending && !window.confirm("事项保存结果待核对。关闭后可从事项页查询原回执。仍要关闭吗？"))
      return;
    close();
  }

  function updateContext(next: Context): void {
    const changed = context.canWrite !== next.canWrite;
    context = next;
    ui.deadline.min = newTask ? context.today : "";
    if (changed) {
      needsReview = true;
      if (context.canWrite && (newTask || current)) ui.form.hidden = false;
      ui.notice.textContent = !context.canWrite
        ? "当前只能读取事项，已保留本次填写的内容。"
        : pending
          ? "写入权限已恢复，可以继续核对原提交。"
          : "写入权限已恢复，请重新核对后再提交。";
    }
    saveState();
  }

  function readFailure(error: unknown, notice = ui.notice): void {
    if (signal.aborted) return;
    notice.textContent = statusText(error);
    if (error instanceof PlanError && [401, 403, 404].includes(error.status)) {
      close();
      lost(error);
    }
  }

  async function checkReadAccess(
    error: PlanError,
    childId: string,
    requestSignal: AbortSignal,
  ): Promise<void> {
    if (error.status === 401) {
      readFailure(error);
    } else if ([403, 404].includes(error.status)) {
      try {
        const subject = { ...scope, childId };
        const access = await readContext(subject, requestSignal);
        if (id) await readTask(subject, id, requestSignal);
        requestSignal.throwIfAborted();
        updateContext({ ...context, canWrite: access.canWrite, today: access.today });
      } catch (failure) {
        if (!requestSignal.aborted) readFailure(failure);
      }
    }
  }

  function selectedOwner(): string | null {
    const value = ui.owner.value;
    return !ui.owner.disabled && ui.owner.selectedOptions[0]?.disabled === false && isUuid(value)
      ? value
      : null;
  }

  function saveState() {
    if (signal.aborted) return;
    const locked = !context.canWrite || busy || pending !== null;
    const requiresReopen = current?.status === "closed" && ui.status.value !== "open";
    const invalidStatus = current && ui.status.selectedOptions[0]?.disabled !== false;
    for (const field of [ui.title, ui.deadline, ui.note, ui.result, ui.reason])
      field.readOnly = locked;
    ui.child.disabled = locked || !newTask || Boolean(context.child);
    ui.status.disabled = locked;
    ui.owner.disabled = locked || ownersRequest !== null || ui.owner.options.length < 2;
    ui.moreOwners.disabled = locked || ownersRequest !== null;
    ui.moreChildren.disabled = locked || loadingChildren;
    ui.moreHistory.disabled = busy || historyRequest !== null;
    ui.save.disabled =
      locked || needsReview || !selectedOwner() || Boolean(requiresReopen || invalidStatus);
    ui.sync.hidden = !needsReview && pending === null;
    ui.sync.disabled = busy || !context.canWrite;
    ui.sync.textContent = pending ? "重试原提交" : newTask ? "重新核对可分配成员" : "核对最新版本";
    ui.close.disabled = busy;
    ui.resultField.hidden = current?.status === "closed";
  }

  async function loadChildren(append: boolean): Promise<void> {
    if (signal.aborted || loadingChildren || (append && !childCursor)) return;
    loadingChildren = true;
    saveState();
    try {
      const page = await readChildren(scope, "", append ? childCursor : null, signal);
      signal.throwIfAborted();
      if (!append) ui.child.replaceChildren(new Option("请选择关联儿童", ""));
      for (const item of page.data) {
        if (![...ui.child.options].some((option) => option.value === item.childId))
          ui.child.add(new Option(item.nickname, item.childId));
      }
      childCursor = page.cursor;
      ui.moreChildren.hidden = childCursor === null;
      if (!append && !page.data.length) ui.notice.textContent = "当前机构范围内没有可选儿童。";
    } catch (error) {
      readFailure(error);
    } finally {
      loadingChildren = false;
      saveState();
    }
  }

  async function loadOwners(append: boolean, task = current): Promise<boolean> {
    if (signal.aborted || (append && (!ownerCursor || ownersRequest))) return false;
    const child = task?.childId ?? context.child?.childId ?? ui.child.value;
    const retained = ownerChoice ?? task?.ownerId ?? "";
    ownersRequest?.abort();
    if (!append) {
      ui.owner.replaceChildren(new Option("请选择负责人", ""));
      ui.moreOwners.hidden = true;
      ownerCursor = null;
    }
    if (!isUuid(child)) {
      ownersRequest = null;
      ui.ownerNotice.textContent = "请先选择关联儿童。";
      saveState();
      return false;
    }
    const request = new AbortController();
    ownersRequest = request;
    const requestSignal = AbortSignal.any([signal, request.signal]);
    ui.ownerNotice.textContent = "正在核对可分配成员…";
    saveState();
    try {
      const page = await readAssignees(scope, child, append ? ownerCursor : null, requestSignal);
      requestSignal.throwIfAborted();
      const lookUpRetained =
        !append && isUuid(retained) && !page.data.some((person) => sameId(person.userId, retained));
      const verified = lookUpRetained
        ? await readAssignee(scope, child, retained, requestSignal)
        : null;
      requestSignal.throwIfAborted();
      const hasOwner = (value: string) =>
        Array.from(ui.owner.options).some((option) => sameId(option.value, value));
      for (const person of verified ? [verified, ...page.data] : page.data) {
        if (!hasOwner(person.userId)) {
          ui.owner.add(
            new Option(`${person.displayName} · ${roleNames[person.role]}`, person.userId),
          );
        }
      }
      const selection = Array.from(ui.owner.options).find((option) =>
        sameId(option.value, retained),
      );
      ui.owner.value = selection?.value ?? "";
      ownerCursor = page.cursor;
      ui.moreOwners.hidden = ownerCursor === null;
      if (ownerChoice && !selection)
        ui.ownerNotice.textContent =
          ownerCursor && !lookUpRetained
            ? "上次选择尚未核实，可加载更多成员或重新选择。"
            : "上次选择已不在可分配清单，请重新选择。";
      else if (task && !hasOwner(task.ownerId))
        ui.ownerNotice.textContent =
          task.ownerStatus === "unavailable"
            ? "原负责人已失权，请重新分配。"
            : ownerCursor && !(lookUpRetained && sameId(task.ownerId, retained))
              ? "原负责人尚未核实，可加载更多成员或重新分配。"
              : "原负责人不在当前可分配清单，请重新分配。";
      else
        ui.ownerNotice.textContent =
          ui.owner.options.length < 2 && !ownerCursor
            ? "当前没有可分配且有这名儿童访问权的成员。"
            : "";
      return true;
    } catch (error) {
      if (!requestSignal.aborted) {
        ui.ownerNotice.textContent = statusText(error);
        if (!append) needsReview = true;
        if (error instanceof PlanError) await checkReadAccess(error, child, requestSignal);
      }
      return false;
    } finally {
      if (!requestSignal.aborted) {
        ownersRequest = null;
        saveState();
      }
    }
  }

  function display(task: Collaboration, draft?: UpdateDraft): void {
    ui.heading.textContent = task.title;
    ui.context.textContent = `${context.name} · ${task.childName}`;
    ui.detail.hidden = false;
    ui.detail.replaceChildren(
      element(
        "p",
        `负责人 ${task.ownerName} · ${statusLabels[task.status]} · 版本 ${task.revision}`,
      ),
      element("p", `截止日期 ${task.deadline}${task.overdue ? " · 已超期" : ""}`),
    );
    if (task.note) ui.detail.append(element("p", `事项说明：${task.note}`));
    if (task.result) ui.detail.append(element("p", `处理结果：${task.result}`));
    if (task.ownerStatus !== "eligible")
      ui.detail.append(
        element(
          "p",
          task.ownerStatus === "unknown" ? "负责人权限暂无法核实。" : "原负责人已失权。",
        ),
      );
    if (context.canWrite) ui.form.hidden = false;
    ui.deadline.value = draft?.deadline ?? task.deadline;
    ui.status.replaceChildren(
      ...transitions[task.status].map((status) => new Option(statusLabels[status], status)),
    );
    if (draft?.status && !transitions[task.status].includes(draft.status)) {
      const previous = new Option(`${statusLabels[draft.status]}（当前不可选择）`, draft.status);
      previous.disabled = true;
      ui.status.add(previous);
    }
    ui.status.value = draft?.status ?? task.status;
    ui.result.value = draft?.result ?? (task.status === "closed" ? "" : (task.result ?? ""));
    ui.reason.value = draft?.reason ?? "";
    saveState();
  }

  async function loadHistory(append: boolean, revision?: number): Promise<boolean> {
    if (!id) return true;
    if (signal.aborted || (append && (!historyCursor || historyRequest))) return false;
    historyRequest?.abort();
    const request = new AbortController();
    historyRequest = request;
    const requestSignal = AbortSignal.any([signal, request.signal]);
    saveState();
    ui.historyNotice.textContent = "正在读取变更历史…";
    try {
      const page = await readHistory(scope, id, append ? historyCursor : null, requestSignal);
      requestSignal.throwIfAborted();
      if (revision !== undefined && page.data[0] && page.data[0].revision !== revision)
        throw new PlanError("核对期间事项已更新，请重新读取版本和历史。", 409);
      if (!append) ui.history.replaceChildren();
      for (const entry of page.data) ui.history.append(historyItem(entry, context.timezone));
      historyCursor = page.cursor;
      ui.moreHistory.hidden = historyCursor === null;
      ui.historyNotice.textContent = ui.history.childElementCount
        ? ""
        : "当前没有可查看的变更记录。";
      return true;
    } catch (error) {
      if (!requestSignal.aborted) readFailure(error, ui.historyNotice);
      return false;
    } finally {
      if (!requestSignal.aborted) {
        historyRequest = null;
        saveState();
      }
    }
  }

  function content(): Create | Update {
    const ownerId = selectedOwner();
    const deadline = ui.deadline.value;
    if (!ownerId) throw new PlanError("请选择现有可分配成员。", 422);
    if (!isDay(deadline)) throw new PlanError("请填写截止日期。", 422);
    if (current === null) {
      const title = clean(ui.title.value, 80, "事项标题");
      const childId = context.child?.childId ?? ui.child.value;
      if (!title || !isUuid(childId)) throw new PlanError("请填写事项标题并选择关联儿童。", 422);
      if (deadline < context.today) throw new PlanError("截止日期不能早于机构当地今天。", 422);
      const note = clean(ui.note.value, 2_000, transfer ? "转交原因" : "事项说明");
      if (transfer && !note) throw new PlanError("请填写转交原因。", 422);
      return {
        orgId: scope.orgId,
        childId,
        title,
        ownerId,
        deadline,
        note: note || null,
      };
    }
    const status = ui.status.value;
    if (!isStatus(status) || ui.status.selectedOptions[0]?.disabled)
      throw new PlanError("请选择当前可用的事项状态。", 422);
    const result =
      current.status === "closed" ? null : clean(ui.result.value, 2_000, "处理结果") || null;
    const changeReason = clean(ui.reason.value, 2_000, "变更原因");
    if (status === "closed" && !result) throw new PlanError("关闭前请填写处理结果。", 422);
    if (
      (current.status === "closed" ||
        (deadline !== current.deadline && deadline < context.today)) &&
      !changeReason
    )
      throw new PlanError("请填写变更原因。", 422);
    const patch: Update = {
      expectedRevision: current.revision,
      ...(!sameId(ownerId, current.ownerId) ? { ownerId } : {}),
      ...(deadline !== current.deadline ? { deadline } : {}),
      ...(status !== current.status ? { status } : {}),
      ...(current.status !== "closed" && (status === "closed" || result !== current.result)
        ? { result }
        : {}),
      ...(changeReason ? { changeReason } : {}),
    };
    if (!["ownerId", "deadline", "status", "result"].some((key) => Object.hasOwn(patch, key)))
      throw new PlanError("请选择要保存的变更。", 422);
    return patch;
  }

  async function save(retry: boolean): Promise<void> {
    const operation = pending;
    if (signal.aborted || !operation || busy || !context.canWrite) return;
    const { body, key, childId } = operation;
    busy = true;
    ui.notice.textContent = retry ? "正在核对原提交…" : "正在保存…";
    saveState();
    const reference = { operationId: key, childId, collaborationId: operation.id };
    const persisted = rememberTaskOperation(scope, reference);
    let ownerMessage: string | undefined;
    try {
      const task =
        operation.id === null
          ? await createTask(scope, operation.body, key, signal)
          : await updateTask({ ...scope, childId }, operation.id, operation.body, key, signal);
      if (signal.aborted) return;
      clearTaskOperation(scope, reference);
      close();
      saved(task);
    } catch (error) {
      if (signal.aborted) return;
      ui.notice.textContent = statusText(error);
      if (error instanceof PlanError) {
        if (error.code === "COLLABORATION_OWNER_UNAVAILABLE") {
          pending = null;
          needsReview = true;
          const rejectedOwner = body.ownerId ?? current?.ownerId ?? "";
          const choice = ownerChoice ?? current?.ownerId ?? "";
          if (sameId(choice, rejectedOwner)) ownerChoice = "";
          for (const option of Array.from(ui.owner.options)) {
            if (option.value && sameId(option.value, rejectedOwner)) option.remove();
          }
          ui.owner.value = ownerChoice ?? "";
          ownerMessage = error.message;
        } else if (
          error.status === 409 &&
          id &&
          error.code &&
          error.code !== "IDEMPOTENCY_MISMATCH"
        ) {
          pending = null;
          needsReview = true;
          ui.notice.textContent += " 已保留填写内容，请先核对最新版本。";
        } else if (error.code && [400, 422].includes(error.status)) {
          pending = null;
        } else if ([401, 403, 404].includes(error.status)) {
          if (!retry && error.code) pending = null;
          await checkReadAccess(error, childId, signal);
        }
      }
      if (!retry && !pending && !signal.aborted) clearTaskOperation(scope, reference);
      if (pending && !signal.aborted) {
        ui.notice.textContent +=
          error instanceof PlanError && error.status === 429
            ? " 已保留原提交，请稍后重试。"
            : " 保存结果待核对，可重试原提交。";
        if (!persisted) ui.notice.textContent += " 当前浏览器无法跨刷新保留恢复编号。";
      }
    } finally {
      busy = false;
      saveState();
    }
    if (ownerMessage) await review(ownerMessage);
  }

  ui.form.addEventListener(
    "submit",
    (event) => {
      event.preventDefault();
      if (signal.aborted || ui.form.hidden || ui.save.disabled) return;
      try {
        const body = content();
        const key = crypto.randomUUID();
        if ("childId" in body) pending = { id: null, childId: body.childId, key, body };
        else if (current)
          pending = { id: current.collaborationId, childId: current.childId, key, body };
        void save(false);
      } catch (error) {
        ui.notice.textContent = statusText(error);
      }
    },
    { signal },
  );
  ui.form.addEventListener(
    "input",
    () => {
      dirty = true;
    },
    { signal },
  );
  ui.form.addEventListener(
    "change",
    () => {
      dirty = true;
    },
    { signal },
  );

  async function review(ownerMessage?: string): Promise<void> {
    if (signal.aborted || busy || pending || !needsReview || !context.canWrite) return;
    const old = current;
    const status = ui.status.value;
    const draft: UpdateDraft | undefined = old
      ? {
          ...(ui.deadline.value !== old.deadline ? { deadline: ui.deadline.value } : {}),
          ...(isStatus(status) && status !== old.status ? { status } : {}),
          ...(ui.result.value !== (old.status === "closed" ? "" : (old.result ?? ""))
            ? { result: ui.result.value }
            : {}),
          reason: ui.reason.value,
        }
      : undefined;
    busy = true;
    ui.notice.textContent = ownerMessage ?? "正在核对最新版本、历史和可分配成员…";
    saveState();
    try {
      const task = id ? await readTask(scope, id, signal) : null;
      signal.throwIfAborted();
      if (old && task && !sameId(task.childId, old.childId))
        throw new PlanError("事项关联已变化，请重新打开。", 404);
      const [owners, history] = await Promise.all([
        loadOwners(false, task),
        loadHistory(false, task?.revision),
      ]);
      if (signal.aborted || !context.canWrite) return;
      if (!owners || !history) {
        ui.notice.textContent = "核对尚未完成，本次填写的内容已保留。";
        return;
      }
      needsReview = false;
      current = task;
      if (task) display(task, draft);
      ui.notice.textContent = ownerMessage ?? "已核对最新资料，请检查保留的修改后再保存。";
    } catch (error) {
      readFailure(error);
    } finally {
      busy = false;
      saveState();
    }
  }

  ui.sync.addEventListener(
    "click",
    () => {
      if (pending) void save(true);
      else void review();
    },
    { signal },
  );
  ui.status.addEventListener("change", saveState, { signal });
  ui.owner.addEventListener(
    "change",
    () => {
      ownerChoice = ui.owner.value;
      saveState();
    },
    { signal },
  );
  ui.child.addEventListener(
    "change",
    () => {
      ownerChoice = undefined;
      needsReview = false;
      void loadOwners(false);
    },
    { signal },
  );
  ui.moreOwners.addEventListener(
    "click",
    () => {
      void loadOwners(true);
    },
    { signal },
  );
  ui.moreChildren.addEventListener(
    "click",
    () => {
      void loadChildren(true);
    },
    { signal },
  );
  ui.moreHistory.addEventListener(
    "click",
    () => {
      void loadHistory(true);
    },
    { signal },
  );

  if (newTask && context.canWrite) {
    ui.form.hidden = false;
    if (context.child) {
      ui.child.replaceChildren(new Option(context.child.nickname, context.child.childId));
      ui.context.textContent = `${context.name} · ${context.child.nickname}`;
      void loadOwners(false);
    } else {
      ui.child.replaceChildren(new Option("请选择关联儿童", ""));
      void loadChildren(false);
    }
    saveState();
  } else if (id) {
    void readTask(scope, id, signal)
      .then((task) => {
        signal.throwIfAborted();
        current = task;
        ui.notice.textContent = "";
        display(task);
        if (context.canWrite) void loadOwners(false);
        void loadHistory(false);
      })
      .catch(readFailure);
  }
}
