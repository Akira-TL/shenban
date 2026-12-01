import {
  createMemberInvitation,
  MemberInvitationError,
  readMemberInvitation,
  readMemberInvitationOperation,
  revokeMemberInvitation,
} from "../member-invitations/index.ts";
import type {
  CreateMemberInvitationBody,
  RevokeMemberInvitationBody,
} from "../member-invitations/index.ts";
import { sameSet } from "../member-invitations/primitives.ts";
import {
  MemberMutationError,
  patchMember,
  readMember,
  readMemberOperation,
} from "../member-mutations/index.ts";
import type { PatchMember } from "../member-mutations/index.ts";
import { TeamEditor, localDate } from "./editor.ts";
import {
  clearPending,
  loadPending,
  pendingInOtherOrganizations,
  savePending,
  type PendingTeamOperation,
} from "./recovery.ts";
import { accessFailure, failure, type TeamWorkspace } from "./workspace.ts";

type Attempt =
  | {
      readonly operation: PendingTeamOperation;
      readonly kind: "invite";
      readonly body: CreateMemberInvitationBody;
    }
  | {
      readonly operation: PendingTeamOperation;
      readonly kind: "member";
      readonly body: PatchMember;
    }
  | {
      readonly operation: PendingTeamOperation;
      readonly kind: "revoke";
      readonly body: RevokeMemberInvitationBody;
    };

export class TeamMutations {
  pending: PendingTeamOperation | null = null;
  otherPending = 0;
  private attempt: Attempt | null = null;
  private controller: AbortController | null = null;
  private running = false;

  constructor(
    readonly workspace: TeamWorkspace,
    readonly editor: TeamEditor,
  ) {}

  restore(): void {
    const actor = this.workspace.session?.data.userId;
    const orgId = this.workspace.state.selectedOrgId;
    if (
      this.attempt &&
      (this.attempt.operation.actorId !== actor || this.attempt.operation.orgId !== orgId)
    )
      this.suspend();
    this.pending = actor ? loadPending(actor, orgId) : null;
    this.otherPending = actor ? pendingInOtherOrganizations(actor, orgId) : 0;
    if (this.pending) {
      this.workspace.state.notice = {
        kind: "info",
        message: "有一项提交结果尚待核对。请查询原操作，避免重复提交。",
      };
    }
    this.workspace.changed();
  }

  loseIdentity(): void {
    this.controller?.abort();
    this.attempt = null;
    this.pending = null;
    this.otherPending = 0;
    this.running = false;
  }

  suspend(): void {
    this.controller?.abort();
    this.attempt = null;
    this.running = false;
  }

  async submit(): Promise<void> {
    const state = this.editor.state;
    const session = this.workspace.session;
    if (
      !state ||
      !session ||
      this.running ||
      state.kind === "details" ||
      !["ready", "error"].includes(state.phase)
    )
      return;
    if (this.pending) {
      state.message = "请先核对原操作的实际结果，再提交新的修改。";
      this.editor.render();
      return;
    }
    let reserved = false;
    try {
      const operation: PendingTeamOperation = {
        actorId: session.data.userId,
        orgId: state.orgId,
        operationId: crypto.randomUUID(),
        kind: state.kind === "invite" ? "invite" : state.kind === "revoke" ? "revoke" : "member",
        targetId: state.member?.membershipId ?? state.invitation?.invitationId ?? null,
        expectedRevision: state.member?.revision ?? state.invitation?.revision ?? null,
      };
      if (state.kind === "invite") {
        const body: CreateMemberInvitationBody = {
          name: state.draft.name,
          inviteeContact: state.draft.contact,
          role: state.draft.role,
          resourceIds: [...state.draft.resourceIds],
          actions: [...state.draft.actions],
          expiresAt: new Date(state.draft.expiresAt).toISOString(),
        };
        this.attempt = { operation, kind: "invite", body };
      } else if (state.kind === "revoke" && state.invitation) {
        this.attempt = {
          operation,
          kind: "revoke",
          body: {
            reason: state.draft.reason,
            expectedRevision: state.invitation.revision,
          },
        };
      } else if (state.member) {
        const before = state.member;
        const draft = state.draft;
        const body: PatchMember =
          state.kind === "toggle"
            ? {
                expectedRevision: before.revision,
                status: before.status === "suspended" ? "active" : "suspended",
              }
            : {
                expectedRevision: before.revision,
                ...(draft.role !== before.role ? { role: draft.role } : {}),
                ...(!sameSet(draft.resourceIds, before.resources)
                  ? { resourceIds: [...draft.resourceIds] }
                  : {}),
                ...(!sameSet(draft.actions, before.actions) ? { actions: [...draft.actions] } : {}),
                ...(draft.expiresAt !== localDate(before.expiresAt)
                  ? { expiresAt: new Date(draft.expiresAt).toISOString() }
                  : {}),
              };
        this.attempt = { operation, kind: "member", body };
      } else return;
      savePending(operation);
      this.pending = operation;
      reserved = true;
      await this.retry();
    } catch (error: unknown) {
      if (!reserved) {
        this.attempt = null;
        state.phase = "error";
      }
      state.message =
        error instanceof RangeError
          ? "请填写有效的成员截止时间。"
          : !reserved
            ? "本次恢复标识无法保存，未发送修改请求。请允许会话存储后重试。"
            : failure(error);
      this.editor.render();
    }
  }

  async retry(): Promise<void> {
    const attempt = this.attempt;
    const session = this.workspace.session;
    if (
      !attempt ||
      !session ||
      this.running ||
      attempt.operation.actorId !== session.data.userId ||
      attempt.operation.orgId !== this.workspace.state.selectedOrgId
    )
      return;
    this.running = true;
    const controller = new AbortController();
    this.controller = controller;
    const state = this.editor.state;
    if (state) {
      state.phase = "submitting";
      state.message = null;
      this.editor.render();
    }
    this.workspace.state.busy = true;
    this.workspace.changed();
    const operation = attempt.operation;
    try {
      if (attempt.kind === "invite") {
        const result = await createMemberInvitation(
          operation.orgId,
          attempt.body,
          operation.operationId,
          session.meta.csrfToken,
          controller.signal,
        );
        if (!this.current(attempt)) return;
        if (state && state === this.editor.state) state.result = result.data;
      } else if (attempt.kind === "revoke" && operation.targetId) {
        await revokeMemberInvitation(
          operation.orgId,
          operation.targetId,
          attempt.body,
          operation.operationId,
          session.meta.csrfToken,
          controller.signal,
        );
      } else if (attempt.kind === "member" && operation.targetId) {
        await patchMember({
          orgId: operation.orgId,
          membershipId: operation.targetId,
          body: attempt.body,
          idempotencyKey: operation.operationId,
          csrfToken: session.meta.csrfToken,
          signal: controller.signal,
        });
      }
      if (!this.current(attempt)) return;
      this.confirmed(
        operation.kind === "invite"
          ? "邀请已创建，等待收件人验证接受。"
          : operation.kind === "revoke"
            ? "邀请已撤销，原邀请不能继续接受。"
            : "成员变更已提交，正在重新核对当前状态。",
      );
      await this.workspace.boot();
    } catch (error: unknown) {
      if (!this.current(attempt)) return;
      const unknown =
        (error instanceof MemberInvitationError || error instanceof MemberMutationError) &&
        error.outcomeUnknown;
      if (!unknown) {
        this.pending = this.forget(operation) ? null : operation;
        this.attempt = null;
      }
      if (state && state === this.editor.state) {
        state.phase = unknown ? "unknown" : "error";
        state.message = failure(error);
        this.editor.render();
      }
      this.workspace.state.notice = { kind: "error", message: failure(error) };
      if (accessFailure(error)) {
        this.editor.close();
        this.workspace.reject(error);
      }
    } finally {
      if (this.controller === controller) {
        this.running = false;
        this.workspace.state.busy = false;
        this.workspace.changed();
      }
    }
  }

  private current(attempt: Attempt): boolean {
    return (
      this.attempt === attempt &&
      this.workspace.session?.data.userId === attempt.operation.actorId &&
      this.workspace.state.selectedOrgId === attempt.operation.orgId
    );
  }

  private confirmed(message: string): void {
    const operation = this.pending;
    const cleared = !operation || this.forget(operation);
    this.pending = cleared ? null : operation;
    this.attempt = null;
    if (!cleared) message += " 本地恢复标识未能清理，请查询原操作核对，避免重复提交。";
    if (this.editor.state) {
      this.editor.state.phase = "complete";
      this.editor.state.message = message;
      this.editor.render();
    }
    this.workspace.state.notice = { kind: cleared ? "success" : "info", message };
  }

  private forget(operation: PendingTeamOperation): boolean {
    try {
      clearPending(operation);
      return true;
    } catch {
      return false;
    }
  }

  canRetry(): boolean {
    return (
      this.attempt !== null &&
      !this.running &&
      this.attempt.operation.actorId === this.workspace.session?.data.userId &&
      this.attempt.operation.orgId === this.workspace.state.selectedOrgId
    );
  }

  finishTracking(operation: PendingTeamOperation): boolean {
    if (
      this.pending !== operation ||
      this.workspace.session?.data.userId !== operation.actorId ||
      this.workspace.state.selectedOrgId !== operation.orgId
    )
      return false;
    if (!this.forget(operation)) {
      this.workspace.state.notice = {
        kind: "error",
        message: "本地核对标识未能清理，记录仍已保留。",
      };
      this.workspace.changed();
      return false;
    }
    this.controller?.abort();
    this.pending = null;
    this.attempt = null;
    this.running = false;
    this.workspace.state.notice = {
      kind: "info",
      message:
        "已结束本次跟踪，未撤回原请求。后续修改请按最新状态重新确认。" +
        ` 原操作标识：${operation.operationId}`,
    };
    this.workspace.changed();
    return true;
  }

  async query(): Promise<void> {
    const operation = this.pending;
    if (!operation || this.running || this.workspace.session?.data.userId !== operation.actorId)
      return;
    if (this.workspace.state.selectedOrgId !== operation.orgId) {
      this.workspace.state.notice = {
        kind: "info",
        message: "请先选择原提交所属机构，再查询原操作。",
      };
      this.workspace.changed();
      return;
    }
    this.running = true;
    const controller = new AbortController();
    this.controller = controller;
    const currentScope = () =>
      this.pending === operation &&
      this.workspace.session?.data.userId === operation.actorId &&
      this.workspace.state.selectedOrgId === operation.orgId &&
      !controller.signal.aborted;
    try {
      if (operation.kind === "member") {
        const snapshot = await readMemberOperation({
          orgId: operation.orgId,
          operationId: operation.operationId,
          signal: controller.signal,
        });
        if (!currentScope()) return;
        if (
          snapshot.data.result.membershipId !== operation.targetId ||
          (operation.expectedRevision !== null &&
            snapshot.data.result.revision !== operation.expectedRevision + 1)
        )
          throw new MemberMutationError("原操作回执与待核对的成员或版本不一致。", {
            kind: "contract",
          });
        const current = await readMember({
          orgId: operation.orgId,
          membershipId: snapshot.data.result.membershipId,
          signal: controller.signal,
        });
        if (!currentScope()) return;
        this.confirmed(`原修改已提交。当前成员版本为${current.data.revision}，状态已重新读取。`);
      } else {
        const snapshot = await readMemberInvitationOperation(
          operation.orgId,
          operation.operationId,
          controller.signal,
        );
        if (!currentScope()) return;
        if (
          operation.kind === "revoke" &&
          (snapshot.data.result.invitationId !== operation.targetId ||
            (operation.expectedRevision !== null &&
              snapshot.data.result.revision !== operation.expectedRevision + 1))
        )
          throw new MemberInvitationError("原操作回执与待核对的邀请或版本不一致。", {
            kind: "contract",
          });
        const current = await readMemberInvitation(
          operation.orgId,
          snapshot.data.result.invitationId,
          controller.signal,
        );
        if (!currentScope()) return;
        this.confirmed(
          current.data.status === "revoked"
            ? "原操作已提交，当前邀请已撤销。"
            : current.data.status === "accepted"
              ? "原操作已提交，邀请现已被接受；成员状态需单独核对。"
              : current.data.status === "expired"
                ? "原操作已提交，邀请目前已过期。"
                : "原操作已提交，当前邀请仍待接受。",
        );
      }
      if (this.workspace.state.selectedOrgId === operation.orgId) await this.workspace.boot();
    } catch (error: unknown) {
      if (!currentScope()) return;
      const message = "原提交结果尚未确认，保留原提交标识。" + failure(error);
      this.workspace.state.notice = { kind: "error", message };
      if (this.editor.state) {
        this.editor.state.phase = "unknown";
        this.editor.state.message = message;
        this.editor.render();
      }
    } finally {
      this.running = false;
      this.workspace.changed();
    }
  }
}
