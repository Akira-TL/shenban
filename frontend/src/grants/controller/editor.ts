import { GrantError, readGrant, readGrantContext } from "../api/index.ts";
import type {
  GrantConfiguration,
  GrantContext,
  GrantFieldError,
  GrantTarget,
  GrantView,
  SaveGrant,
  ConsentPurpose,
} from "../api/index.ts";
import { isGrantScope } from "../api/primitives.ts";
import { editableDate, expiryForDraft, mergeRangeDraft } from "../flow/forms.ts";
import { familyDate } from "../dates.ts";
import type { FamilyScope } from "../flow/state.ts";
import { failureMessage, failureStatus } from "../flow/state.ts";
import type { FamilyWorkspace } from "../flow/workspace.ts";
import { renderConfirmDialog, renderRangeDialog } from "../view/index.ts";
import type { RangeDraft, ViewNotice } from "../view/index.ts";
import type { FamilyDialog } from "./dialog.ts";
import type { GrantRequests } from "./requests.ts";
import { completedMessage, showGrantRead } from "./editor-view.ts";

interface RangeEdit {
  readonly scope: FamilyScope;
  context: GrantContext;
  base: GrantConfiguration | null;
  draft: RangeDraft;
  dateEdited: boolean;
  errors: readonly GrantFieldError[];
  notice: ViewNotice | null;
  conflict: boolean;
}

interface Confirmation {
  readonly scope: FamilyScope;
  readonly kind: "enable" | "revoke";
  readonly grant: GrantView;
  confirmed: boolean;
  planWrite: boolean;
  assessmentWrite: boolean;
  notice: ViewNotice | null;
}

const purposes: readonly ConsentPurpose[] = [
  "service",
  "recognition_adaptation",
  "voice_synthesis",
  "model_improvement",
];

export class GrantEditor {
  range: RangeEdit | null = null;
  confirmation: Confirmation | null = null;
  dirty = false;
  private request: AbortController | null = null;
  private readonly workspace: FamilyWorkspace;
  private readonly dialog: FamilyDialog;
  private readonly mutations: GrantRequests;

  constructor(workspace: FamilyWorkspace, dialog: FamilyDialog, mutations: GrantRequests) {
    this.workspace = workspace;
    this.dialog = dialog;
    this.mutations = mutations;
  }

  get active(): boolean {
    return this.range !== null || this.confirmation !== null || this.request !== null;
  }

  close(restore = true): void {
    this.request?.abort();
    this.request = null;
    this.range = null;
    this.confirmation = null;
    this.dirty = false;
    this.dialog.close(restore);
  }

  private target(context: GrantContext): GrantTarget {
    const subject = context.policy.subject;
    return {
      childId: this.workspace.selectedId ?? "",
      expectedGuardianId: this.workspace.session?.data.userId,
      subjectType: subject.subjectType,
      subjectId: subject.subjectId,
      orgId: subject.orgId,
    };
  }

  private restoreTarget(grant: GrantView | null): () => HTMLElement | null {
    return () =>
      grant
        ? document.querySelector<HTMLElement>(
            `[data-action="grant-edit"][data-grant-id="${CSS.escape(grant.grantId)}"]`,
          )
        : document.querySelector<HTMLElement>('[data-action="grant-add"]');
  }

  openContext(context: GrantContext, scope: FamilyScope): void {
    if (
      !this.workspace.matches(scope) ||
      !this.workspace.state.selectedChild ||
      this.mutations.currentPending()
    )
      return;
    this.close(false);
    const current = context.currentGrant;
    this.range = {
      scope,
      context,
      base: current,
      dateEdited: current?.status === "expired",
      draft: {
        scopes:
          current?.scopes ?? (context.policy.scopes.includes("report.read") ? ["report.read"] : []),
        purposes: current?.purposes ?? ["service"],
        expiresDate:
          current && current.status !== "expired"
            ? editableDate(current.expiresAt, this.workspace.timezone)
            : "",
        confirmPlanWrite: false,
      },
      errors: [],
      notice: null,
      conflict: false,
    };
    this.dialog.show(this.rangeView(), this.restoreTarget(current), () => this.cancel());
  }

  async open(grant: GrantView): Promise<void> {
    if (!(await this.workspace.revalidate())) return;
    const scope = this.workspace.scope();
    if (!scope || this.mutations.currentPending()) return;
    this.request?.abort();
    const controller = new AbortController();
    this.request = controller;
    showGrantRead(this.dialog, this.restoreTarget(grant), () => this.cancel());
    try {
      const reply = await readGrantContext({
        childId: scope.childId,
        expectedGuardianId: scope.userId,
        subjectType: grant.subjectType,
        subjectId: grant.subjectId,
        orgId: grant.orgId,
        minimumRevision: grant.revision,
        signal: controller.signal,
      });
      if (!controller.signal.aborted && this.workspace.matches(scope))
        this.openContext(reply.data, scope);
    } catch (error: unknown) {
      if (!controller.signal.aborted && this.workspace.matches(scope)) {
        this.close();
        await this.report(error, scope);
      }
    }
  }

  async confirm(grant: GrantView, kind: "enable" | "revoke"): Promise<void> {
    if (!(await this.workspace.revalidate())) return;
    const scope = this.workspace.scope();
    if (!scope || this.mutations.currentPending()) return;
    this.close(false);
    const controller = new AbortController();
    this.request = controller;
    showGrantRead(this.dialog, this.restoreTarget(grant), () => this.cancel());
    try {
      const target: GrantTarget = {
        childId: scope.childId,
        expectedGuardianId: scope.userId,
        subjectType: grant.subjectType,
        subjectId: grant.subjectId,
        orgId: grant.orgId,
        signal: controller.signal,
      };
      const current =
        kind === "revoke"
          ? (await readGrant({ ...target, minimumRevision: grant.revision })).data
          : (await readGrantContext({ ...target, minimumRevision: grant.revision })).data
              .currentGrant;
      if (controller.signal.aborted || !this.workspace.matches(scope)) return;
      if (!current) throw new Error("这个对象没有当前可确认的授权，请重新读取。");
      this.confirmation = {
        scope,
        kind,
        grant: current,
        confirmed: false,
        planWrite: false,
        assessmentWrite: false,
        notice: null,
      };
      this.dialog.show(this.confirmView(), this.restoreTarget(current), () => this.cancel());
    } catch (error: unknown) {
      if (!controller.signal.aborted && this.workspace.matches(scope)) {
        this.close();
        await this.report(error, scope);
      }
    }
  }

  private rangeView(): HTMLDialogElement {
    const state = this.range;
    const child = this.workspace.state.selectedChild;
    if (!state || !child) throw new Error("请重新核对儿童后修改范围。");
    const node = renderRangeDialog({
      child,
      context: state.context,
      draft: state.draft,
      minimumDate: familyDate(this.workspace.now(), this.workspace.timezone),
      timezone: this.workspace.timezone,
      errors: state.errors,
      notice: state.notice,
      busy: this.workspace.state.busy,
      canSave:
        this.workspace.matches(state.scope) && !this.mutations.currentPending() && !state.conflict,
    });
    if (state.conflict) {
      const reload = document.createElement("button");
      reload.type = "button";
      reload.className = "family-button";
      reload.dataset.action = "grant-refresh-context";
      reload.textContent = "读取最新范围并保留我的修改";
      node.append(reload);
    }
    return node;
  }

  private confirmView(): HTMLDialogElement {
    const state = this.confirmation;
    const child = this.workspace.state.selectedChild;
    if (!state || !child) throw new Error("请重新核对儿童后确认授权。");
    return renderConfirmDialog({
      child,
      kind: state.kind,
      grant: state.grant,
      configuration:
        state.kind === "revoke" ? (state.grant.authorization ?? state.grant) : state.grant,
      timezone: this.workspace.timezone,
      confirmed: state.confirmed,
      planWriteConfirmed: state.planWrite,
      assessmentWriteConfirmed: state.assessmentWrite,
      notice: state.notice,
      busy: this.workspace.state.busy,
      canConfirm: this.workspace.matches(state.scope),
    });
  }

  render(): void {
    if (this.range) this.dialog.update(this.rangeView());
    else if (this.confirmation) this.dialog.update(this.confirmView());
  }

  input(target: EventTarget | null): void {
    if (!(target instanceof HTMLInputElement) || target.disabled || this.workspace.state.busy)
      return;
    const state = this.range;
    if (state) {
      const draft = state.draft;
      if (target.name === "scopes") {
        const scope = target.value;
        if (isGrantScope(scope))
          state.draft = {
            ...draft,
            scopes: target.checked
              ? [...new Set([...draft.scopes, scope])]
              : draft.scopes.filter((item) => item !== scope),
          };
      } else if (target.name === "purposes") {
        const purpose = purposes.find((item) => item === target.value);
        if (purpose && purpose !== "service")
          state.draft = {
            ...draft,
            purposes: target.checked
              ? [...new Set([...draft.purposes, purpose])]
              : draft.purposes.filter((item) => item !== purpose),
          };
      } else if (target.name === "expiresDate") {
        state.dateEdited = true;
        state.draft = { ...draft, expiresDate: target.value };
      } else if (target.name === "confirmPlanWrite")
        state.draft = { ...draft, confirmPlanWrite: target.checked };
      this.dirty = true;
      state.errors = [];
      this.render();
    } else if (this.confirmation) {
      if (target.name === "authorizationConfirmed") this.confirmation.confirmed = target.checked;
      if (target.name === "confirmPlanWrite") this.confirmation.planWrite = target.checked;
      if (target.name === "confirmAssessmentWrite")
        this.confirmation.assessmentWrite = target.checked;
      this.render();
    }
  }

  async submit(): Promise<void> {
    const state = this.range;
    if (!state || state.conflict || this.workspace.state.busy || this.mutations.currentPending())
      return;
    if (
      !(await this.workspace.revalidate()) ||
      this.range !== state ||
      !this.workspace.matches(state.scope)
    )
      return;
    try {
      const service = this.workspace.currentConsents.find(
        (item) => item.purpose === "service" && this.workspace.activeConsent(item),
      );
      if (!service) throw new Error("必要服务同意已失效，请先核对用途同意。");
      const expires = expiryForDraft(
        state.draft.expiresDate,
        state.base,
        this.workspace.timezone,
        state.dateEdited,
      );
      if (Date.parse(expires) <= this.workspace.now())
        throw new Error("授权截止时间已过，请重新选择有效期。");
      const body: SaveGrant = {
        subjectType: state.context.policy.subject.subjectType,
        scopes: state.draft.scopes,
        purposes: state.draft.purposes,
        consentId: service.consentId,
        expiresAt: expires,
        status: "configured",
        expectedRevision: state.context.currentGrant?.revision ?? 0,
        orgId: state.context.policy.subject.orgId,
        confirmPlanWrite: state.draft.confirmPlanWrite,
      };
      await this.mutations.run(
        this.target(state.context),
        body,
        state.scope,
        (current) => this.completed(current),
        (error) => {
          if (this.range === state) {
            this.setRangeError(error);
            this.render();
          }
        },
      );
    } catch (error: unknown) {
      if (this.range === state) {
        this.setRangeError(error);
        this.render();
      }
    }
  }

  async submitConfirmation(): Promise<void> {
    const state = this.confirmation;
    if (!state || !state.confirmed || this.workspace.state.busy || this.mutations.currentPending())
      return;
    if (
      state.kind === "enable" &&
      ((state.grant.scopes.includes("plan.write") && !state.planWrite) ||
        (state.grant.scopes.includes("assessment.write") && !state.assessmentWrite))
    )
      return;
    if (!(await this.workspace.revalidate()) || this.confirmation !== state) return;
    const grant = state.grant;
    const body: SaveGrant = {
      subjectType: grant.subjectType,
      scopes: grant.scopes,
      purposes: grant.purposes,
      consentId: grant.consentId,
      expiresAt: grant.expiresAt,
      status: state.kind === "enable" ? "active" : "revoked",
      expectedRevision: grant.revision,
      orgId: grant.orgId,
      confirmPlanWrite: state.planWrite,
      confirmAssessmentWrite: state.assessmentWrite,
    };
    await this.mutations.run(
      {
        childId: state.scope.childId,
        expectedGuardianId: state.scope.userId,
        subjectType: grant.subjectType,
        subjectId: grant.subjectId,
        orgId: grant.orgId,
      },
      body,
      state.scope,
      (current) => this.completed(current),
      (error) => {
        if (this.confirmation === state) {
          state.notice = { tone: "error", message: failureMessage(error) };
          this.render();
        }
      },
    );
  }

  private setRangeError(error: unknown): void {
    if (!this.range) return;
    this.range.notice = { tone: "error", message: failureMessage(error) };
    this.range.errors = error instanceof GrantError ? error.fieldErrors : [];
    this.range.conflict = error instanceof GrantError && error.code === "REVISION_CONFLICT";
  }

  async reload(): Promise<void> {
    const state = this.range;
    if (!state || this.workspace.state.busy || !(await this.workspace.revalidate())) return;
    const reply = await readGrantContext(this.target(state.context));
    if (this.range !== state || !this.workspace.matches(state.scope)) return;
    const fresh = reply.data.currentGrant;
    if (state.base && fresh)
      state.draft = mergeRangeDraft(
        state.draft,
        state.base,
        fresh,
        this.workspace.timezone,
        state.dateEdited,
      );
    state.context = reply.data;
    state.base = fresh;
    state.conflict = false;
    state.errors = [];
    state.notice = {
      tone: "info",
      message: "已读取最新范围，保留你实际修改的项目；请核对后保存。",
    };
    this.render();
  }

  cancel(): void {
    if (this.mutations.active) this.mutations.stopWaiting();
    this.close();
  }

  private completed(current: GrantView): void {
    this.close();
    this.workspace.patch({
      notice: {
        tone: current.effectiveStatus === "blocked" ? "info" : "success",
        message: completedMessage(current),
      },
    });
  }

  private async report(error: unknown, scope: FamilyScope): Promise<void> {
    if (!this.workspace.matches(scope)) return;
    if (failureStatus(error) === 401) this.workspace.reject(error);
    else if (
      (![403, 404].includes(failureStatus(error)) || (await this.workspace.revalidate())) &&
      this.workspace.matches(scope)
    )
      this.workspace.patch({ notice: { tone: "error", message: failureMessage(error) } });
  }
}
