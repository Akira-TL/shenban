import type { FamilyDialog } from "../controller/dialog.ts";
import type { FamilyWorkspace } from "../flow/workspace.ts";
import type { FamilyScope } from "../flow/state.ts";
import { failureMessage, failureStatus } from "../flow/state.ts";
import { MemberInvitationError } from "../../member-invitations/http.ts";
import {
  createFamilyInvitation,
  readFamilyInvitation,
  readFamilyInvitationContext,
  readFamilyInvitationOperation,
} from "./client.ts";
import { invitationBinding } from "./list.ts";
import type { FamilyInvitationList } from "./list.ts";
import { emptyDraft, invitationBody } from "./compose.ts";
import { invitationEditorView, updateDeadline } from "./editor-view.ts";
import type { InvitationEditorState } from "./editor-view.ts";
import type { FamilyInvitation, FamilyInvitationBinding } from "./contracts.ts";
import { forgetId, pendingId, rememberId } from "./reference.ts";

export class FamilyInvitationEditor {
  private state: InvitationEditorState | null = null;
  private scope: FamilyScope | null = null;
  private request: AbortController | null = null;
  private readonly workspace: FamilyWorkspace;
  private readonly dialog: FamilyDialog;
  private readonly list: FamilyInvitationList;
  private readonly changed: () => void;

  constructor(
    workspace: FamilyWorkspace,
    dialog: FamilyDialog,
    list: FamilyInvitationList,
    changed: () => void,
  ) {
    this.workspace = workspace;
    this.dialog = dialog;
    this.list = list;
    this.changed = changed;
  }

  get active(): boolean {
    return this.state !== null;
  }
  get busy(): boolean {
    return this.state?.busy === true;
  }
  get dirty(): boolean {
    const draft = this.state?.draft;
    return !!draft && !!(draft.name || draft.contact || draft.duration || draft.confirmed);
  }

  get pending(): string | null {
    const scope = this.workspace.scope();
    if (!scope) return null;
    try {
      return pendingId(invitationBinding(this.workspace, scope));
    } catch {
      return null;
    }
  }

  close(restore = true): void {
    this.request?.abort();
    this.request = null;
    this.state = null;
    this.scope = null;
    if (this.dialog.element?.id === "family-invitation-editor") this.dialog.close(restore);
    this.changed();
  }

  render(): void {
    if (this.state && this.scope && this.workspace.matches(this.scope))
      this.dialog.update(invitationEditorView(this.state));
  }

  private start(
    mode: InvitationEditorState["mode"],
    sourceId?: string,
  ): InvitationEditorState | null {
    const scope = this.workspace.scope();
    const child = this.workspace.state.selectedChild;
    if (!scope || !child) return null;
    this.close(false);
    this.scope = scope;
    this.state = {
      mode,
      childName: child.nickname,
      zone: this.workspace.timezone,
      draft: emptyDraft(),
      policy: null,
      record: null,
      sharePath: null,
      manualCopy: false,
      message: "正在读取…",
      busy: false,
      canForget: false,
    };
    this.dialog.show(
      invitationEditorView(this.state),
      () => {
        if (sourceId) {
          const row = document.querySelector<HTMLElement>(
            `button[data-action="family-invitation"][data-invitation-id="${CSS.escape(sourceId)}"]`,
          );
          if (row) return row;
        }
        return (
          document.querySelector<HTMLElement>(
            'button[data-action="family-invite"]:not(:disabled)',
          ) ?? document.querySelector<HTMLElement>('button[data-action="family-members-refresh"]')
        );
      },
      () => this.close(),
    );
    return this.state;
  }

  private async readOrWrite(
    state: InvitationEditorState,
    action: (binding: FamilyInvitationBinding, current: () => boolean) => Promise<void>,
  ): Promise<void> {
    const scope = this.scope;
    if (!scope || this.state !== state || state.busy || !this.workspace.matches(scope)) return;
    this.request?.abort();
    const controller = new AbortController();
    this.request = controller;
    state.busy = true;
    this.changed();
    const current = () =>
      this.state === state && !controller.signal.aborted && this.workspace.matches(scope);
    try {
      if (!(await this.workspace.revalidate()) || !current()) return;
      await action(
        { ...invitationBinding(this.workspace, scope), signal: controller.signal },
        current,
      );
    } catch (error: unknown) {
      if (!current()) return;
      const status = failureStatus(error);
      if (status === 401) this.workspace.reject(error);
      else if (![403, 404].includes(status) || (await this.workspace.revalidate())) {
        if (current()) state.message = failureMessage(error);
      }
    } finally {
      if (this.request === controller) {
        this.request = null;
        state.busy = false;
        if (current()) this.changed();
      }
    }
  }

  async openCreate(): Promise<void> {
    if (this.pending) {
      await this.recover();
      return;
    }
    const state = this.start("compose");
    if (!state) return;
    await this.readOrWrite(state, async (binding, current) => {
      const reply = await readFamilyInvitationContext(binding);
      if (!current()) return;
      state.policy = reply;
      state.message = reply.data.available ? "" : (reply.data.reason ?? "当前邀请资格不可用。");
      this.workspace.observe(reply.meta.serverTime);
    });
  }

  async openDetail(record: FamilyInvitation): Promise<void> {
    const state = this.start("detail", record.invitationId);
    if (!state) return;
    await this.readOrWrite(state, async (binding, current) => {
      const reply = await readFamilyInvitation({
        ...binding,
        invitationId: record.invitationId,
        minimumRevision: record.revision,
      });
      if (!current()) return;
      state.record = reply.data;
      state.message = "";
      this.workspace.observe(reply.meta.serverTime);
    });
  }

  input(target: EventTarget | null): void {
    const state = this.state;
    if (
      !state ||
      state.mode !== "compose" ||
      state.busy ||
      !(target instanceof HTMLInputElement || target instanceof HTMLSelectElement) ||
      target.form?.id !== "family-invitation-create-form"
    )
      return;
    if (target.name === "confirmed" && target instanceof HTMLInputElement) {
      state.draft.confirmed = target.checked;
      return;
    }
    const name = target.name;
    if (
      name !== "name" &&
      name !== "contact" &&
      name !== "date" &&
      name !== "duration" &&
      name !== "minutes"
    )
      return;
    if (state.draft[name] === target.value) return;
    state.draft[name] = target.value;
    state.draft.confirmed = false;
    const check = target.form.querySelector<HTMLInputElement>("#family-invite-confirmed");
    if (check) check.checked = false;
    if (name === "duration") this.render();
    else {
      const cutoff = target.form.querySelector<HTMLElement>("#family-invite-expiry");
      if (cutoff) updateDeadline(cutoff, state);
    }
  }

  async submit(): Promise<void> {
    const state = this.state;
    const policy = state?.policy;
    if (!state || state.mode !== "compose" || !policy || state.busy) return;
    await this.readOrWrite(state, async (binding, current) => {
      const fresh = await readFamilyInvitationContext(binding);
      if (!current()) return;
      this.workspace.observe(fresh.meta.serverTime);
      if (
        !fresh.data.available ||
        fresh.data.policyVersion !== policy.data.policyVersion ||
        fresh.data.policyDigest !== policy.data.policyDigest
      ) {
        state.policy = fresh;
        state.draft.confirmed = false;
        state.draft.duration = "";
        state.message = fresh.data.reason ?? "邀请权限已有更新，请重新核对并选择有效期。";
        return;
      }
      const body = invitationBody(state.draft, policy, this.workspace.now());
      const csrf = this.workspace.session?.meta.csrfToken;
      if (!csrf || !current()) return;
      const operation = crypto.randomUUID();
      rememberId(binding, operation);
      let received = false;
      try {
        const reply = await createFamilyInvitation({
          ...binding,
          body,
          context: policy,
          csrfToken: csrf,
          idempotencyKey: operation,
        });
        received = true;
        if (!current()) return;
        const persisted = await readFamilyInvitation({
          ...binding,
          invitationId: reply.data.invitationId,
          minimumRevision: reply.data.revision,
        });
        if (!current()) return;
        forgetId(binding, operation);
        state.mode = "detail";
        state.record = persisted.data;
        state.sharePath =
          persisted.data.revision === reply.data.revision &&
          persisted.data.effectiveStatus === "invited"
            ? reply.data.acceptancePath
            : null;
        state.draft = emptyDraft();
        state.message = state.sharePath ? "" : "已读回家庭邀请。";
        await this.list.read();
      } catch (error: unknown) {
        if (!current()) return;
        if (
          !received &&
          error instanceof MemberInvitationError &&
          !error.outcomeUnknown &&
          error.details?.code !== "IDEMPOTENCY_MISMATCH"
        ) {
          forgetId(binding, operation);
          state.draft.confirmed = false;
          throw error;
        }
        state.mode = "pending";
        state.draft = emptyDraft();
        state.message = "创建结果待核对，请查询这次提交。";
        if (failureStatus(error) === 401) throw error;
      }
    });
  }

  async recover(): Promise<void> {
    const operation = this.pending;
    if (!operation || this.busy) return;
    const state = this.state?.mode === "pending" ? this.state : this.start("pending");
    if (!state) return;
    state.canForget = false;
    await this.readOrWrite(state, async (binding, current) => {
      let record: FamilyInvitation;
      try {
        record = (await readFamilyInvitationOperation({ ...binding, operationId: operation })).data
          .result;
      } catch (error: unknown) {
        if (failureStatus(error) !== 404) throw error;
        if (!current()) return;
        await this.list.read();
        if (!current()) return;
        const page = this.workspace.state.family.invitations;
        state.canForget = !page.error && (page.phase === "ready" || page.phase === "empty");
        state.message = state.canForget
          ? "尚未查到这次提交，家庭邀请列表已更新。你可以继续查询，或只结束本机查询。"
          : "尚未查到这次提交，请稍后重新查询。";
        return;
      }
      if (!current()) return;
      const reply = await readFamilyInvitation({
        ...binding,
        invitationId: record.invitationId,
        minimumRevision: record.revision,
      });
      if (!current()) return;
      forgetId(binding, operation);
      state.mode = "detail";
      state.record = reply.data;
      state.message = "已查到原提交，以下为本次读到的邀请状态。";
      await this.list.read();
    });
  }

  forget(): void {
    const scope = this.scope;
    const operation = this.pending;
    if (
      !scope ||
      !this.state?.canForget ||
      this.busy ||
      !operation ||
      !this.workspace.matches(scope)
    )
      return;
    forgetId(invitationBinding(this.workspace, scope), operation);
    this.close();
  }

  async copy(): Promise<void> {
    const state = this.state;
    const record = state?.record;
    const path = state?.sharePath;
    if (!state || !record || !path || state.busy) return;
    await this.readOrWrite(state, async (binding, current) => {
      const reply = await readFamilyInvitation({
        ...binding,
        invitationId: record.invitationId,
        minimumRevision: record.revision,
      });
      if (!current()) return;
      state.record = reply.data;
      state.manualCopy = false;
      if (reply.data.effectiveStatus !== "invited" || reply.data.revision !== record.revision) {
        state.sharePath = null;
        state.message = "邀请状态已变化，请查看当前状态。";
        return;
      }
      try {
        await navigator.clipboard.writeText(new URL(path, location.origin).href);
        if (current()) state.message = "邀请链接已复制，请发给受邀人。";
      } catch {
        if (current()) {
          state.manualCopy = true;
          state.message = "请手动复制下方邀请链接。";
        }
      }
    });
    if (state.manualCopy && this.state === state) {
      const link = this.dialog.element?.querySelector<HTMLInputElement>("#family-invite-share");
      link?.focus();
      link?.select();
    }
  }
}
