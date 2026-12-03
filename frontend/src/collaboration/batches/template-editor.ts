import { restoreSession } from "../../account/api.ts";
import type { IdentityResponse } from "../../account/contracts.ts";
import { listPlans, PlanError, savePlan } from "../../plans/api.ts";
import type { PendingSave, Plan, PlanPage } from "../../plans/contracts.ts";
import { PlanEditor } from "../../plans/editor.ts";
import { control, sameSession, statusText } from "../../plans/navigation.ts";
import { readArchive, responseStatus } from "../children/api.ts";
import { el, planLabel, showTasks } from "./view.ts";

interface TemplateScope {
  readonly childId: string;
  readonly orgId: string;
  readonly groupId: string | null;
  readonly age: number | null;
  readonly identity: IdentityResponse;
  readonly signal: AbortSignal;
}

function draft(page: PlanPage | null): Plan | null {
  return page?.plans.find((plan) => plan.status === "draft") ?? null;
}

export class TemplateEditor {
  readonly message = control("batches-template-message", HTMLElement);
  private readonly picker = control("batches-template-version", HTMLSelectElement);
  private readonly fork = control("batches-derive", HTMLButtonElement);
  private readonly snapshot = control("batches-template", HTMLElement);
  private readonly retry = control("batches-template-retry", HTMLButtonElement);
  private readonly latest = control("batches-template-latest", HTMLButtonElement);
  private readonly comparison = control("batches-template-review", HTMLElement);
  private readonly latestContent = control("batches-template-latest-content", HTMLElement);
  private readonly adopt = control("batches-template-adopt", HTMLButtonElement);
  private readonly keep = control("batches-template-keep", HTMLButtonElement);
  private readonly editor: PlanEditor;
  private scope: TemplateScope | null = null;
  private page: PlanPage | null = null;
  private selected: Plan | null = null;
  private reviewed: PlanPage | null = null;
  private pending: PendingSave | null = null;
  private copying = false;
  private locked = false;
  private activeRequest = false;
  private conflict = false;
  private editorBusy = false;

  constructor(
    private readonly changed: () => void,
    private readonly sessionFailure: (error: unknown) => void,
  ) {
    this.editor = new PlanEditor(
      () => this.prepare(),
      (error) => (this.message.textContent = error.message),
      () => this.changed(),
    );
    this.picker.addEventListener("change", () => {
      const requested = this.page?.plans.find((plan) => plan.planVersionId === this.picker.value);
      if (requested && this.confirmLeave()) this.choose(requested);
      else this.picker.value = this.selected?.planVersionId ?? "";
    });
    this.fork.addEventListener("click", () => this.forkTemplate());
    this.retry.addEventListener("click", () => void this.save());
    this.latest.addEventListener("click", () => void this.review());
    this.adopt.addEventListener("click", () => {
      if (!this.scope || !this.reviewed || !this.confirmLeave()) return;
      this.bind(this.scope, this.reviewed, draft(this.reviewed)?.planVersionId);
      this.message.textContent = "已采用服务器上的计划版本。";
    });
    this.keep.addEventListener("click", () => {
      if (!this.reviewed || this.activeRequest || this.locked) return;
      const current = draft(this.reviewed);
      const text = current
        ? `将当前表单保存为服务器草稿 r${current.revision} 的下一次修订？`
        : "将当前表单保存为这个孩子的新草稿？";
      if (window.confirm(text)) this.prepare(current);
    });
  }

  get plan(): Plan | null {
    return this.selected;
  }

  get busy(): boolean {
    return this.activeRequest;
  }

  get hasLocalChanges(): boolean {
    return this.editor.dirty || this.pending !== null;
  }

  get needsSave(): boolean {
    return this.copying || this.hasLocalChanges;
  }

  get canPreview(): boolean {
    return Boolean(
      this.selected?.tasks.length && !this.conflict && !this.activeRequest && !this.needsSave,
    );
  }

  matches(value: Pick<Plan, "planVersionId" | "revision" | "status">): boolean {
    const selected = this.selected;
    return Boolean(
      selected &&
      selected.planVersionId === value.planVersionId &&
      selected.revision === value.revision &&
      (selected.status !== "draft" || value.status === "draft"),
    );
  }

  confirmLeave(): boolean {
    if (this.activeRequest) return false;
    if (this.pending) return window.confirm("草稿提交结果待核对。仍要离开并放弃在此重试吗？");
    return !this.editor.dirty || window.confirm("要放弃这份模板中尚未保存的修改吗？");
  }

  setLocked(value: boolean): void {
    if (this.locked === value) return;
    this.locked = value;
    this.controls();
  }

  clear(): void {
    this.scope = this.page = this.selected = this.reviewed = this.pending = null;
    this.copying = this.activeRequest = this.conflict = this.editorBusy = false;
    this.editor.clear();
    this.editor.form.hidden = true;
    this.picker.replaceChildren();
    this.snapshot.replaceChildren();
    this.latestContent.replaceChildren();
    this.message.textContent = "";
    this.controls();
  }

  bind(scope: TemplateScope, page: PlanPage, preferred?: string): void {
    this.scope = scope;
    this.page = page;
    this.picker.replaceChildren(
      ...page.plans.map(
        (plan) =>
          new Option(
            plan.status === "draft" ? `草稿 r${plan.revision}` : planLabel(plan),
            plan.planVersionId,
          ),
      ),
    );
    this.choose(
      page.plans.find((plan) => plan.planVersionId === preferred) ?? page.plans[0] ?? null,
    );
  }

  private choose(selected: Plan | null, copy = false): void {
    this.selected = selected;
    this.copying = copy;
    this.conflict = false;
    this.reviewed = this.pending = null;
    this.picker.value = selected?.planVersionId ?? "";
    this.latestContent.replaceChildren();
    this.message.textContent = "";
    const scope = this.scope;
    const context = this.page?.context;
    const edit = Boolean(context?.canEdit && (!selected || selected.status === "draft" || copy));
    this.editor.form.hidden = !edit;
    this.snapshot.hidden = edit;
    this.snapshot.replaceChildren(...(!edit && selected ? showTasks(selected) : []));
    if (edit && context && scope) this.editor.show(context, scope.age, selected, true, copy);
    else this.editor.clear();
    this.editorBusy = false;
    if (copy && selected) {
      this.message.textContent = `以${planLabel(selected)}为来源。确认保存后建立共用草稿。`;
    } else if (context && !context.canEdit) {
      this.message.textContent = selected
        ? "当前账号可查看此模板。"
        : "这名儿童尚无可查阅的计划版本。";
    }
    this.controls();
    this.changed();
  }

  private controls(): void {
    const disabled = this.activeRequest || this.locked;
    const editorBusy = disabled || this.pending !== null;
    if (editorBusy !== this.editorBusy) {
      this.editorBusy = editorBusy;
      this.editor.setBusy(editorBusy);
    }
    this.picker.disabled = editorBusy || !this.page?.plans.length;
    this.fork.hidden =
      !this.page?.context.canEdit || !this.selected || this.selected.status === "draft";
    this.fork.disabled = editorBusy;
    this.fork.textContent = this.copying
      ? "返回已保存版本"
      : draft(this.page)
        ? "打开当前草稿"
        : "从此版本创建草稿";
    this.retry.hidden = this.pending === null;
    this.latest.hidden = !this.conflict;
    this.comparison.hidden = this.reviewed === null;
    this.retry.disabled =
      this.latest.disabled =
      this.adopt.disabled =
      this.keep.disabled =
        disabled;
  }

  private forkTemplate(): void {
    if (this.fork.disabled || this.fork.hidden || !this.selected || !this.confirmLeave()) return;
    const existing = draft(this.page);
    if (this.copying) this.choose(this.selected);
    else if (existing) this.choose(existing);
    else this.choose(this.selected, true);
  }

  private async verify(scope: TemplateScope): Promise<IdentityResponse> {
    const signal = AbortSignal.any([scope.signal, AbortSignal.timeout(15000)]);
    const identity = await restoreSession(signal);
    if (!sameSession(scope.identity, identity))
      throw new PlanError("账号会话已变化，请重新核对。", 401);
    await readArchive(scope, signal);
    signal.throwIfAborted();
    return identity;
  }

  private prepare(replacement?: Plan | null): void {
    const scope = this.scope;
    if (!scope || this.editor.form.hidden || !this.editor.writable || this.locked || this.pending)
      return;
    if (this.conflict && replacement === undefined) {
      this.message.textContent = "请先核对服务器草稿，再选择如何处理本地修改。";
      return;
    }
    try {
      const body = this.editor.body();
      const base =
        replacement !== undefined
          ? replacement
          : this.selected?.status === "draft"
            ? this.selected
            : null;
      const preserved = new Set(base?.tasks.map((task) => task.planTaskId));
      this.pending = {
        childId: scope.childId,
        organizationId: scope.orgId,
        planId: base?.planId ?? null,
        operationId: crypto.randomUUID(),
        body: {
          ...body,
          tasks: body.tasks.map((task) =>
            task.planTaskId && !preserved.has(task.planTaskId)
              ? { ...task, planTaskId: undefined }
              : task,
          ),
          ...(base
            ? { expectedRevision: base.revision }
            : this.copying && this.selected?.version
              ? { derivedFrom: this.selected.planVersionId }
              : {}),
        },
      };
      void this.save();
    } catch (error) {
      this.message.textContent = statusText(error);
    }
  }

  private async save(): Promise<void> {
    const { scope, pending, page } = this;
    if (!scope || !pending || !page || this.activeRequest || this.locked) return;
    this.activeRequest = true;
    this.message.textContent = "正在保存共用草稿…";
    this.controls();
    this.changed();
    let checkPermission = false;
    try {
      const current = await this.verify(scope);
      const saved = await savePlan(pending, current.meta.csrfToken, scope.signal);
      if (this.scope !== scope || scope.signal.aborted) return;
      const currentPage = this.reviewed ?? page;
      this.bind(
        scope,
        {
          context: currentPage.context,
          plans: [saved, ...currentPage.plans.filter((plan) => plan.status !== "draft")],
        },
        saved.planVersionId,
      );
      this.message.textContent = `已保存共用草稿 r${saved.revision}，可以重新预览分发。`;
    } catch (error) {
      if (this.scope !== scope || scope.signal.aborted) return;
      const status = responseStatus(error);
      if (status === 401) {
        this.sessionFailure(error);
        return;
      }
      if (status >= 400 && status < 500 && status !== 429) this.pending = null;
      if (status === 409) {
        this.conflict = true;
        this.reviewed = null;
        this.message.textContent = "服务器草稿已变化。本地修改已保留，请核对服务器版本。";
      } else {
        checkPermission = status === 403 || status === 404;
        this.message.textContent = this.pending
          ? "保存结果暂待核对。可用原操作编号重试。"
          : statusText(error);
      }
    } finally {
      if (this.scope === scope) {
        this.activeRequest = false;
        this.controls();
        this.changed();
      }
    }
    if (checkPermission && this.scope === scope) void this.review(true);
  }

  private async review(permissionOnly = false): Promise<void> {
    const scope = this.scope;
    if (!scope || this.pending || this.activeRequest || this.locked) return;
    this.activeRequest = true;
    this.controls();
    this.changed();
    try {
      await this.verify(scope);
      const page = await listPlans(
        { childId: scope.childId, organizationId: scope.orgId },
        scope.signal,
      );
      if (this.scope !== scope || scope.signal.aborted) return;
      if (!page.context.canEdit) {
        this.bind(scope, page, this.selected?.planVersionId);
        this.message.textContent = "编辑授权已变化。当前可查看已保存的版本。";
      } else if (!permissionOnly) {
        this.reviewed = page;
        const plan = draft(page);
        this.latestContent.replaceChildren(
          ...(plan
            ? [el("p", `服务器草稿 r${plan.revision}`), ...showTasks(plan)]
            : [el("p", "服务器当前没有共用草稿。")]),
        );
        this.controls();
        control("batches-template-review-title", HTMLElement).focus();
      }
    } catch (error) {
      if (this.scope !== scope || scope.signal.aborted) return;
      const status = responseStatus(error);
      if (status === 401) {
        this.sessionFailure(error);
        return;
      }
      if (status === 403 || status === 404) this.clear();
      this.message.textContent = statusText(error);
    } finally {
      if (this.scope === scope) {
        this.activeRequest = false;
        this.controls();
      }
      this.changed();
    }
  }
}
