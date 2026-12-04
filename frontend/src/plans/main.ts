import "@fontsource-variable/noto-sans-sc";
import "@phosphor-icons/web/duotone/style.css";
import "@phosphor-icons/web/bold/style.css";
import "./style.css";
import { AccountError, restoreSession } from "../account/api.ts";
import type { IdentityResponse } from "../account/contracts.ts";
import { PlanError, listChildren, listPlans, savePlan } from "./api.ts";
import type {
  ChildSummary,
  PendingSave,
  Plan,
  PlanMode,
  PlanPage,
  Scope,
  TaskInput,
} from "./contracts.ts";
import { PlanEditor } from "./editor.ts";
import { PublicationPanel } from "./publication.ts";
import type { PublicationView } from "./publication.ts";
import type { PublicationReceipt } from "./publication-api.ts";
import { WithdrawalPanel } from "./withdrawal/panel.ts";
import type { WithdrawalView } from "./withdrawal/panel.ts";
import {
  allowedRole,
  control,
  currentOrganizations,
  parameter,
  sameSession,
  statusText,
  workspacePath,
} from "./navigation.ts";

const mode: PlanMode = location.pathname === "/therapist/plans" ? "therapist" : "guardian";
const path = mode === "therapist" ? "/therapist/plans" : "/parent/training";
const referrer = new URL(document.referrer || location.origin);
const fromMessages =
  mode === "guardian" &&
  referrer.origin === location.origin &&
  referrer.pathname === "/parent/messages";
const fromAnalysis =
  mode === "guardian" &&
  referrer.origin === location.origin &&
  referrer.pathname === "/parent/analysis";
const fromStaffMessages =
  mode === "therapist" &&
  referrer.origin === location.origin &&
  referrer.pathname === "/collaboration/notifications";
const page = control("plan-main", HTMLElement);
const scopeBox = control("plan-scope", HTMLElement);
const content = control("plan-content", HTMLElement);
const organization = control("plan-org", HTMLSelectElement);
const childPicker = control("plan-child", HTMLSelectElement);
const subject = control("plan-subject", HTMLElement);
const scopeNote = control("plan-scope-note", HTMLElement);
const notice = control("plan-notice", HTMLElement);
const retry = control("plan-retry", HTMLButtonElement);
const versionRegion = control("plan-version-region", HTMLElement);
const versionPicker = control("plan-version", HTMLSelectElement);
const versionDetail = control("plan-version-detail", HTMLElement);
const derive = control("plan-derive", HTMLButtonElement);
const submission = control("plan-save-message", HTMLElement);
const repeat = control("plan-repeat", HTMLButtonElement);
const readLatest = control("plan-read-latest", HTMLButtonElement);
const rebase = control("plan-rebase", HTMLButtonElement);
const adopt = control("plan-adopt", HTMLButtonElement);

function accessFailure(error: unknown): boolean {
  return (
    (error instanceof PlanError || error instanceof AccountError) &&
    [401, 403, 404, 410].includes(error.status)
  );
}

function planLabel(plan: Plan): string {
  if (plan.status === "draft") return `当前草稿 · r${plan.revision}`;
  const status = {
    active: "生效中",
    published: "已发布",
    superseded: "历史版本",
    withdrawing: "撤回中",
    withdrawn: "已撤回",
  };
  return `第 ${plan.version} 版 · ${status[plan.status]}`;
}

function ownTask(task: TaskInput, preserved: ReadonlySet<string>): TaskInput {
  return task.planTaskId && !preserved.has(task.planTaskId)
    ? { ...task, planTaskId: undefined }
    : task;
}

class Workspace {
  private lifetime: AbortController | null = null;
  private session: IdentityResponse | null = null;
  private scope: Scope | null = null;
  private child: ChildSummary | null = null;
  private data: PlanPage | null = null;
  private selected: Plan | null = null;
  private copyFrom: string | null = null;
  private newest: Plan | null = null;
  private pending: PendingSave | null = null;
  private saving = false;
  private expiry: ReturnType<typeof setTimeout> | undefined;
  private readonly publication = new PublicationPanel(
    () => this.publicationView(),
    (receipt, view) => void this.afterPublication(receipt, view),
    (error) => this.fail(error),
  );
  private readonly withdrawal = new WithdrawalPanel(
    () => this.withdrawalView(),
    (view, signal) => this.reloadWithdrawalPlan(view, signal),
    (error) => this.fail(error),
  );
  private readonly editor = new PlanEditor(
    () => this.prepare(),
    (error) => this.message(error.message),
    () => this.publication.controls(),
  );

  constructor() {
    document.body.dataset.mode = mode;
    if (mode === "therapist") {
      document.title = "康复训练计划 · 声伴";
      control("plan-title", HTMLElement).textContent = "康复训练计划";
    }
    organization.addEventListener("change", () => this.change(null, organization.value || null));
    childPicker.addEventListener("change", () =>
      this.change(childPicker.value || null, organization.value || null),
    );
    versionPicker.addEventListener("change", () => {
      if (this.pending || (this.editor.dirty && !window.confirm("放弃本次未保存的修改吗？"))) {
        versionPicker.value = this.selected?.planVersionId ?? "";
        return;
      }
      this.show(
        this.data?.plans.find((plan) => plan.planVersionId === versionPicker.value) ?? null,
      );
    });
    derive.addEventListener("click", () => {
      const selected = this.selected;
      if (!selected || this.data?.plans.some((plan) => plan.status === "draft")) return;
      this.copyFrom = selected.planVersionId;
      this.show(selected, true);
    });
    retry.addEventListener("click", () => void this.load());
    repeat.addEventListener("click", () => void this.submit());
    readLatest.addEventListener("click", () => void this.readCurrent());
    adopt.addEventListener("click", () => this.show(this.newest));
    rebase.addEventListener("click", () => this.prepare(this.newest));
    window.addEventListener("pagehide", () => this.reset());
    window.addEventListener("pageshow", (event) => {
      if (event.persisted) void this.load();
    });
    window.addEventListener("popstate", () => void this.load());
    window.addEventListener("focus", () => void this.recheck());
    window.addEventListener("online", () => {
      if (!this.scope) void this.load();
    });
    window.setInterval(() => {
      if (!document.hidden) void this.recheck();
    }, 12000);
    void this.load();
  }

  private locationFor(
    childId: string | null,
    orgId: string | null,
    versionId: string | null = null,
  ): void {
    const url = workspacePath(path, childId, orgId, versionId);
    if (location.pathname + location.search !== url) history.replaceState(null, "", url);
    const target =
      mode === "guardian"
        ? workspacePath("/parent/me", childId)
        : workspacePath("/therapist/children", childId, orgId);
    const returnToMessages =
      fromMessages ||
      (fromStaffMessages && orgId !== null && parameter("orgId", referrer.search) === orgId);
    const returnToAnalysis =
      fromAnalysis && childId !== null && parameter("childId", referrer.search) === childId;
    const sourceLabel = returnToAnalysis ? "返回音节分析" : returnToMessages ? "返回消息" : null;
    const back = control("plan-back", HTMLAnchorElement);
    back.href = sourceLabel ? referrer.pathname + referrer.search : target;
    back.referrerPolicy = sourceLabel ? "no-referrer" : "";
    const returnLabel = mode === "guardian" ? "返回我的" : "返回儿童档案";
    back.setAttribute("aria-label", sourceLabel ?? returnLabel);
    control("plan-workbench", HTMLAnchorElement).href = workspacePath("/therapist", childId, orgId);
    control("plan-directory", HTMLAnchorElement).href = workspacePath(
      "/therapist/children",
      childId,
      orgId,
    );
    control("plan-account", HTMLAnchorElement).href =
      `/account?${new URLSearchParams({ next: url })}`;
  }

  private reset(): void {
    this.lifetime?.abort();
    this.lifetime = null;
    this.session = null;
    this.scope =
      this.child =
      this.data =
      this.selected =
      this.copyFrom =
      this.newest =
      this.pending =
        null;
    this.saving = false;
    clearTimeout(this.expiry);
    this.editor.clear();
    this.publication.clear();
    this.withdrawal.clear();
    childPicker.replaceChildren();
    organization.replaceChildren();
    versionPicker.replaceChildren();
    scopeBox.hidden = content.hidden = true;
    subject.textContent = scopeNote.textContent = versionDetail.textContent = "";
    this.message("");
  }

  private fail(error: unknown): void {
    this.reset();
    if ((error instanceof AccountError || error instanceof PlanError) && error.status === 401) {
      this.withdrawal.forget();
    }
    page.setAttribute("aria-busy", "false");
    notice.textContent = statusText(error);
    retry.hidden = false;
  }

  private change(
    childId: string | null,
    orgId: string | null,
    versionId: string | null = null,
  ): void {
    if (
      this.pending ||
      (this.editor.dirty && !window.confirm("切换后会放弃当前未保存的修改。继续吗？"))
    ) {
      childPicker.value = this.scope?.childId ?? "";
      organization.value = this.scope?.organizationId ?? parameter("orgId") ?? "";
      return;
    }
    this.locationFor(childId, orgId, versionId);
    void this.load();
  }

  private async load(): Promise<void> {
    const wantedChild = parameter("childId");
    const wantedOrganization = mode === "therapist" ? parameter("orgId") : null;
    const wantVersion = new URLSearchParams(location.search).has("planVersionId");
    const wantedVersion = parameter("planVersionId");
    const childSpecified = new URLSearchParams(location.search).has("childId");
    this.reset();
    this.locationFor(wantedChild, wantedOrganization, wantedVersion);
    const run = new AbortController();
    this.lifetime = run;
    retry.hidden = true;
    page.setAttribute("aria-busy", "true");
    notice.textContent = "正在核对账号和儿童…";
    try {
      const session = await restoreSession(run.signal);
      if (this.lifetime !== run) return;
      if (!allowedRole(mode, session))
        throw new PlanError("当前账号没有这个工作区的访问权限。", 403);
      this.session = session;
      const remaining =
        Date.parse(session.meta.sessionExpiresAt) - Date.parse(session.meta.serverTime);
      this.expiry = setTimeout(
        () => this.fail(new PlanError("会话已到期，请重新登录。", 401)),
        Math.max(0, remaining),
      );
      const organizations = currentOrganizations(session);
      const orgId =
        mode === "guardian" ? null : (wantedOrganization ?? organizations[0]?.orgId ?? null);
      if (orgId && !organizations.some((item) => item.orgId === orgId))
        throw new PlanError("当前机构无法核对。", 403);
      const children = await listChildren(orgId, run.signal);
      if (this.lifetime !== run) return;
      organization.replaceChildren(
        ...organizations.map(
          (member) => new Option(`机构 · ${member.orgId.slice(-8)}`, member.orgId),
        ),
      );
      organization.value = orgId ?? "";
      control("plan-org-label", HTMLElement).hidden = mode === "guardian";
      childPicker.replaceChildren(
        new Option("请选择儿童", ""),
        ...children.map((child) => new Option(child.nickname, child.childId)),
      );
      const child = wantedChild
        ? children.find((entry) => entry.childId === wantedChild)
        : childSpecified
          ? undefined
          : children.length === 1
            ? children[0]
            : undefined;
      childPicker.value = child?.childId ?? "";
      scopeBox.hidden = false;
      subject.textContent = child ? `${child.nickname}的训练计划` : "选择儿童";
      this.locationFor(child?.childId ?? wantedChild, orgId, wantedVersion);
      if (!child) {
        notice.textContent = childSpecified
          ? "当前儿童无法核对，请重新选择。"
          : children.length
            ? "请选择要查看训练计划的儿童。"
            : "当前没有可查看计划的儿童。";
        return;
      }
      const scope = { childId: child.childId, organizationId: orgId };
      let planPage: PlanPage;
      try {
        planPage = await listPlans(scope, run.signal);
      } catch (error) {
        if (this.lifetime !== run) return;
        if (error instanceof PlanError && [403, 404].includes(error.status)) {
          subject.textContent = "选择儿童";
          notice.textContent = "当前儿童的计划不可查看，可选择另一名儿童。";
          retry.hidden = false;
          return;
        }
        throw error;
      }
      if (this.lifetime !== run) return;
      this.scope = scope;
      this.child = child;
      this.data = planPage;
      scopeNote.textContent = planPage.context.canEdit ? "可编辑草稿" : "当前权限可查看计划";
      notice.textContent = "";
      if (wantVersion) {
        const exact = planPage.plans.find((plan) => plan.planVersionId === wantedVersion);
        if (exact) this.show(exact);
        else notice.textContent = "消息关联的计划版本已无法读取，可选择儿童重新查看当前计划。";
        return;
      }
      this.show(
        planPage.plans.find((item) => item.status === "draft") ?? planPage.plans[0] ?? null,
      );
    } catch (error) {
      if (this.lifetime === run) this.fail(error);
    } finally {
      if (this.lifetime === run) page.setAttribute("aria-busy", "false");
    }
  }

  private show(selected: Plan | null, copy = false): void {
    const sheet = this.data;
    if (!sheet) return;
    this.selected = selected;
    if (!copy) this.copyFrom = null;
    this.newest = null;
    this.showVersions(copy);
    const { context } = sheet;
    const editable = context.canEdit && context.source === mode;
    content.hidden = !editable && selected === null;
    if (content.hidden) notice.textContent = "当前儿童暂无可查看的训练计划。";
    this.editor.show(
      context,
      this.child?.ageYears ?? null,
      selected,
      editable && (copy || !selected || selected.status === "draft"),
      copy,
    );
    if (mode === "guardian" && this.scope && selected && !copy) {
      this.locationFor(this.scope.childId, this.scope.organizationId, selected.planVersionId);
    }
    this.message("");
    this.publication.selected();
    this.withdrawal.selected();
  }

  private showVersions(copy = false): void {
    const sheet = this.data;
    if (!sheet) return;
    const selected = this.selected;
    const { context, plans } = sheet;
    const editable = context.canEdit && context.source === mode;
    const canDerive =
      !copy && editable && selected !== null && !plans.some((plan) => plan.status === "draft");
    const showCurrent = mode === "guardian" && selected !== null && selected.status !== "draft";
    versionRegion.hidden =
      plans.length <= 1 && !canDerive && !showCurrent && !selected?.derivedFrom;
    versionPicker.replaceChildren(
      ...plans.map((plan) => new Option(planLabel(plan), plan.planVersionId)),
    );
    versionPicker.value = selected?.planVersionId ?? "";
    derive.hidden = !canDerive;
    const source =
      selected?.source === "therapist"
        ? "康复师"
        : selected?.source === "batch"
          ? "机构分发"
          : "家长";
    versionDetail.textContent = copy
      ? "基于所选版本新建草稿"
      : selected
        ? `最近保存者角色 · ${source}`
        : "";
    if (!copy && selected?.derivedFrom) {
      const origin = plans.find(
        (plan) =>
          plan.version > 0 &&
          plan.planVersionId === selected.derivedFrom &&
          plan.childId === context.childId,
      );
      const scope = this.scope;
      if (origin && scope) {
        const inspect = document.createElement("button");
        inspect.type = "button";
        inspect.className = "plan-button";
        inspect.textContent = `查看来源第 ${origin.version} 版`;
        inspect.addEventListener("click", () =>
          this.change(scope.childId, scope.organizationId, origin.planVersionId),
        );
        versionDetail.append(" ", inspect);
      } else {
        versionDetail.append(" · 来源版本暂不可查看");
      }
    }
    if (versionRegion.hidden && selected) scopeNote.textContent = `最近保存 · ${source}`;
    else scopeNote.textContent = context.canEdit ? "可编辑草稿" : "当前权限可查看计划";
  }

  private publicationView(): PublicationView | null {
    const { selected, data, session, scope, lifetime } = this;
    if (!selected || !data || !session || !scope || !lifetime) return null;
    return {
      scope,
      plan: selected,
      session,
      signal: lifetime.signal,
      today: data.context.today,
      writable: this.editor.writable && this.copyFrom === null,
      dirty: this.editor.dirty,
    };
  }

  private withdrawalView(): WithdrawalView | null {
    const { selected, data, session, scope, lifetime } = this;
    if (!selected || !data || !session || !scope || !lifetime) return null;
    if (mode !== "guardian" || this.copyFrom !== null || selected.status === "draft") return null;
    const { context } = data;
    return {
      scope,
      plan: selected,
      session,
      signal: lifetime.signal,
      nickname: context.nickname,
      timezone: context.timezone,
      writable: context.canEdit,
    };
  }

  private async reloadWithdrawalPlan(view: WithdrawalView, signal: AbortSignal): Promise<void> {
    const latest = await listPlans(view.scope, signal);
    signal.throwIfAborted();
    const version = latest.plans.find((entry) => entry.planVersionId === view.plan.planVersionId);
    if (!version) throw new PlanError("所选计划版本已无法读取。", 404);
    const changed = this.selected?.status !== version.status;
    this.data = latest;
    this.selected = version;
    this.showVersions();
    if (changed) this.publication.selected();
  }

  private async afterPublication(result: PublicationReceipt, view: PublicationView): Promise<void> {
    try {
      const latest = await listPlans(view.scope, view.signal);
      if (this.lifetime?.signal !== view.signal) return;
      const version = latest.plans.find((entry) => entry.planVersionId === result.planVersionId);
      if (!version) throw new PlanError("已发布的计划暂时无法重新读取，请刷新核对。", 0);
      this.data = latest;
      this.locationFor(view.scope.childId, view.scope.organizationId, version.planVersionId);
      this.show(version);
    } catch (error) {
      if (this.lifetime?.signal !== view.signal) return;
      if (accessFailure(error)) this.fail(error);
      else this.message(statusText(error));
    }
  }

  private message(text: string, conflict = false): void {
    submission.textContent = text;
    repeat.hidden = this.pending === null || this.saving;
    versionPicker.disabled = this.pending !== null;
    readLatest.hidden = !conflict;
    rebase.hidden = adopt.hidden = !conflict || this.newest === null;
  }

  private prepare(replacement: Plan | null = null): void {
    const scope = this.scope;
    if (!scope || !this.editor.writable || this.pending) return;
    try {
      const body = this.editor.body();
      const active = replacement ?? (this.copyFrom === null ? this.selected : null);
      const ids = new Set(active?.tasks.map((task) => task.planTaskId));
      this.pending = {
        ...scope,
        planId: active?.planId ?? null,
        operationId: crypto.randomUUID(),
        body: {
          ...body,
          tasks: body.tasks.map((task) => ownTask(task, ids)),
          ...(active !== null
            ? { expectedRevision: active.revision }
            : this.copyFrom
              ? { derivedFrom: this.copyFrom }
              : {}),
        },
      };
      void this.submit();
    } catch (error) {
      this.message(statusText(error));
    }
  }

  private async submit(): Promise<void> {
    const pending = this.pending;
    const run = this.lifetime;
    const session = this.session;
    if (!pending || !run || !session || this.saving) return;
    this.saving = true;
    this.editor.setBusy(true);
    this.message("正在保存草稿…");
    try {
      const active = await restoreSession(run.signal);
      if (!sameSession(session, active))
        throw new PlanError("账号会话已变化，请重新核对儿童。", 401);
      const saved = await savePlan(pending, active.meta.csrfToken, run.signal);
      if (this.lifetime !== run || !this.data) return;
      this.pending = null;
      this.data = {
        context: this.data.context,
        plans: [
          saved,
          ...this.data.plans.filter((plan) => plan.planVersionId !== saved.planVersionId),
        ],
      };
      this.show(saved);
      this.message("草稿已保存。");
    } catch (error) {
      if (this.lifetime !== run) return;
      if (accessFailure(error)) {
        this.fail(error);
        return;
      }
      const status = error instanceof PlanError ? error.status : 0;
      const conflict = status === 409;
      if (status >= 400 && status < 500 && status !== 429) this.pending = null;
      this.saving = false;
      this.message(
        conflict ? "服务器上的草稿已更新。你的输入仍在，请核对最新版本。" : statusText(error),
        conflict,
      );
    } finally {
      if (this.lifetime === run) {
        this.saving = false;
        this.editor.setBusy(this.pending !== null);
      }
    }
  }

  private async readCurrent(): Promise<void> {
    const scope = this.scope;
    const run = this.lifetime;
    if (!scope || !run || this.pending) return;
    try {
      const latest = await listPlans(scope, run.signal);
      if (this.lifetime !== run) return;
      if (!latest.context.canEdit) {
        this.data = latest;
        this.show(latest.plans[0] ?? null);
        return;
      }
      this.data = latest;
      this.newest = latest.plans.find((entry) => entry.status === "draft") ?? null;
      const revision = this.newest
        ? `服务器草稿 r${this.newest.revision} · ${this.newest.goal}`
        : "服务器上暂无草稿。";
      this.message(revision, true);
    } catch (error) {
      if (this.lifetime !== run) return;
      if (accessFailure(error)) this.fail(error);
      else this.message(statusText(error), true);
    }
  }

  private async recheck(): Promise<void> {
    const run = this.lifetime;
    const scope = this.scope;
    const before = this.session;
    if (!run || !scope || !before || this.saving) return;
    try {
      const session = await restoreSession(run.signal);
      if (!sameSession(before, session)) throw new PlanError("账号会话已变化，请重新核对。", 401);
      const access = await listPlans(scope, run.signal);
      if (this.lifetime === run && this.data?.context.canEdit && !access.context.canEdit) {
        this.pending = null;
        this.data = access;
        this.show(access.plans[0] ?? null);
        notice.textContent = "编辑授权已变化，当前只能查看计划。";
      }
    } catch (error) {
      if (this.lifetime === run && accessFailure(error)) this.fail(error);
    }
  }
}

new Workspace();
