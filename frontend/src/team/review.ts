import { roleNames } from "../account/contracts.ts";
import { readMemberInvitation, type InvitationStatus } from "../member-invitations/index.ts";
import { readMember } from "../member-mutations/index.ts";
import type { MemberStatus } from "../members/contracts.ts";
import type { PendingTeamOperation } from "./recovery.ts";
import { failure, type TeamWorkspace } from "./workspace.ts";

const statuses: Readonly<Record<MemberStatus | InvitationStatus, string>> = {
  invited: "待接受",
  active: "有效",
  suspended: "已停用",
  expired: "已到期",
  accepted: "已接受",
  revoked: "已撤销",
};

function text<K extends keyof HTMLElementTagNameMap>(tag: K, value: string) {
  const element = document.createElement(tag);
  element.textContent = value;
  return element;
}

export class TeamOperationReview {
  private operation: PendingTeamOperation | null = null;
  private controller: AbortController | null = null;
  private generation = 0;

  constructor(
    readonly workspace: TeamWorkspace,
    readonly dialog: HTMLDialogElement,
    readonly complete: (operation: PendingTeamOperation) => boolean,
    readonly close: () => void,
  ) {}

  cancel(): void {
    this.generation++;
    this.controller?.abort();
    this.controller = null;
    this.operation = null;
  }

  async open(operation: PendingTeamOperation): Promise<void> {
    if (this.workspace.state.busy) return;
    this.cancel();
    if (!(await this.workspace.revalidate())) return;
    const generation = this.generation;
    const controller = new AbortController();
    this.controller = controller;
    const current = () =>
      generation === this.generation &&
      !controller.signal.aborted &&
      this.workspace.session?.data.userId === operation.actorId &&
      this.workspace.state.selectedOrgId === operation.orgId &&
      !document.hidden;
    try {
      let description: string;
      if (operation.kind === "member" && operation.targetId) {
        const result = await readMember({
          orgId: operation.orgId,
          membershipId: operation.targetId,
          signal: controller.signal,
        });
        description =
          `最近读取：${result.data.displayName}，${roleNames[result.data.role]}，` +
          `${statuses[result.data.status]}，版本${result.data.revision}。`;
      } else if (operation.kind === "revoke" && operation.targetId) {
        const result = await readMemberInvitation(
          operation.orgId,
          operation.targetId,
          controller.signal,
        );
        description = `最近读取：${result.data.name}的邀请为${statuses[result.data.status]}，版本${result.data.revision}。`;
      } else {
        this.workspace.state.tab = "invitations";
        this.workspace.state.filters = { q: "", role: "", status: "" };
        this.workspace.resetPaging();
        await this.workspace.load();
        if (this.workspace.state.phase !== "ready") throw new Error("邀请清单读取未完成");
        description =
          `已重新读取原机构邀请清单，本页${this.workspace.state.invitations.length}条。` +
          "清单不能证明原创建请求是否已经提交。";
      }
      if (!current()) return;
      this.operation = operation;
      this.render(operation, description);
      this.dialog.showModal();
      this.dialog.querySelector<HTMLElement>("#team-review-title")?.focus();
    } catch (error: unknown) {
      if (!current()) return;
      this.workspace.state.notice = {
        kind: "error",
        message: "当前状态未读取完成，原核对标识已保留。" + failure(error),
      };
      this.workspace.changed();
    }
  }

  async finish(): Promise<void> {
    const operation = this.operation;
    if (!operation || !(await this.workspace.revalidate()) || this.operation !== operation) return;
    if (this.complete(operation)) this.close();
  }

  private render(operation: PendingTeamOperation, description: string): void {
    const frame = document.createElement("div");
    frame.className = "team-dialog-frame";
    const title = text("h2", "核对当前状态后结束跟踪");
    title.id = "team-review-title";
    title.tabIndex = -1;
    const orgName = this.workspace.state.organizations.find(
      (value) => value.orgId === operation.orgId,
    )?.name;
    const identity = text("p", `原机构：${orgName ?? operation.orgId}`);
    const current = text("p", description);
    const explanation = text(
      "p",
      "原请求结果仍未确认。结束本次核对不会撤回已经提交或仍在处理的请求。" +
        "后续修改会重新读取当前状态并检查版本；可保留原操作标识继续查证。",
    );
    explanation.id = "team-review-description";
    const code = text("code", operation.operationId);
    code.className = "team-review-operation";
    const buttons = document.createElement("div");
    buttons.className = "team-dialog-actions";
    const cancel = text("button", "保留并返回");
    cancel.type = "button";
    cancel.className = "team-button";
    cancel.dataset.action = "dialog-close";
    const finish = text("button", "结束本次核对");
    finish.type = "button";
    finish.className = "team-button team-button-primary";
    finish.dataset.action = "finish-pending";
    buttons.append(cancel, finish);
    frame.append(title, identity, current, explanation, code, buttons);
    this.dialog.setAttribute("aria-labelledby", title.id);
    this.dialog.setAttribute("aria-describedby", explanation.id);
    this.dialog.setAttribute("aria-busy", "false");
    this.dialog.className = "team-dialog";
    this.dialog.replaceChildren(frame);
  }
}
