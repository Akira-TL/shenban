import type { ConsentPurpose } from "../../consents/contracts.ts";
import type { FamilyWorkspace } from "../flow/workspace.ts";
import type { GrantEditor } from "./editor.ts";
import type { FamilyReadDialogs } from "./read-dialogs.ts";
import type { GrantRequests } from "./requests.ts";
import type { FamilyConsentEditor } from "./consents/index.ts";
import type { FamilyMembersFlow } from "../family-members/flow.ts";
import type { FamilyInvitationList } from "../family-invitations/list.ts";
import type { FamilyInvitationEditor } from "../family-invitations/editor.ts";
import { FAMILY_REVOCATION_QUERY_ACTION } from "../family-revocations/index.ts";
import type { FamilyRevocationEditor } from "../family-revocations/index.ts";
import { fromGuardianHome, guardianHomePath } from "../../guardian-home/routes.ts";
import { familyReturn } from "./navigation.ts";

interface Host {
  readonly workspace: FamilyWorkspace;
  readonly editor: GrantEditor;
  readonly reads: FamilyReadDialogs;
  readonly requests: GrantRequests;
  readonly consents: FamilyConsentEditor;
  readonly familyMembers: FamilyMembersFlow;
  readonly invitations: FamilyInvitationList;
  readonly inviteEditor: FamilyInvitationEditor;
  readonly revocations: FamilyRevocationEditor;
  prepare(destination: string): Promise<boolean>;
  closeEditors(): void;
  boot(): Promise<void>;
  recipientLink(): string | null;
}

function purpose(value: string | undefined): ConsentPurpose | null {
  return value === "service" ||
    value === "recognition_adaptation" ||
    value === "voice_synthesis" ||
    value === "model_improvement"
    ? value
    : null;
}

export class FamilyActions {
  private readonly host: Host;
  constructor(host: Host) {
    this.host = host;
  }

  async handle(button: HTMLElement): Promise<void> {
    const action = button.dataset.action;
    const { workspace, editor, reads, requests, consents } = this.host;
    if (action === "dialog-close" || action === "consent-write-close") {
      if (this.host.revocations.active) this.host.revocations.close();
      else if (this.host.inviteEditor.active) this.host.inviteEditor.close();
      else if (consents.active) consents.close();
      else if (editor.active) editor.cancel();
      else reads.close();
      return;
    }
    if (action === FAMILY_REVOCATION_QUERY_ACTION) {
      if (this.host.revocations.active || (await this.host.prepare("核对家庭撤销操作")))
        await this.host.revocations.queryPending();
      return;
    }
    if (action === "family-member-revoke" || action === "family-invitation-revoke") {
      if (!workspace.scope() || workspace.selectedId !== button.dataset.childId) return;
      if (!(await this.host.prepare("核对撤销对象"))) return;
      if (action === "family-member-revoke") {
        const member = workspace.state.family.members.items.find(
          (item) => item.relationshipId === button.dataset.relationshipId,
        );
        if (member) this.host.revocations.openMember(member);
      } else {
        const invite = workspace.state.family.invitations.items.find(
          (item) => item.invitationId === button.dataset.invitationId,
        );
        if (invite) this.host.revocations.openInvitation(invite);
      }
      return;
    }
    if (action === "consent-write-query") {
      await consents.queryPending();
      return;
    }
    if (action === "consent-playback-stops") {
      await consents.playbackStops.read();
      return;
    }
    if (action === "consent-pending-query") {
      const selected = purpose(button.dataset.purpose);
      if (!selected || !(await this.host.prepare("核对原用途提交"))) return;
      await consents.openCreate(selected);
      if (consents.pending?.operationId === button.dataset.operationId)
        await consents.queryPending();
      return;
    }
    const profile = action === "navigate" && button.dataset.destination === "profile";
    if (action === "account" || profile) {
      if (!(await this.host.prepare(profile ? "进入「我的」" : "进入账号页面"))) return;
      const session = workspace.session;
      const openHome =
        profile &&
        workspace.state.phase === "ready" &&
        session?.data.status === "active" &&
        session.data.roles.includes("guardian") &&
        Date.parse(session.meta.sessionExpiresAt) > workspace.now();
      location.assign(
        openHome
          ? guardianHomePath(workspace.scope()?.childId)
          : `/account?next=${encodeURIComponent(familyReturn(workspace.selectedId))}`,
      );
      return;
    }
    if (action === "back") {
      const fromHome = fromGuardianHome(location.search);
      if (!(await this.host.prepare(fromHome ? "返回「我的」" : "返回儿童档案"))) return;
      const childId = workspace.selectedId;
      location.assign(
        fromHome
          ? guardianHomePath(workspace.scope()?.childId)
          : childId
            ? `/children?childId=${encodeURIComponent(childId)}`
            : "/children",
      );
      return;
    }
    if (action === "page-retry") {
      if (await this.host.prepare("重新读取本页")) await this.host.boot();
      return;
    }
    if (action === "notice-dismiss") {
      workspace.patch({ notice: null });
      return;
    }
    if (action === "children-open") {
      if (await this.host.prepare("选择另一位儿童")) reads.open("children", action);
      return;
    }
    if (action === "children-retry" || action === "children-more") {
      await workspace.loadChildren(action === "children-more");
      return;
    }
    if (action === "children-select" && button.dataset.childId) {
      const childId = button.dataset.childId;
      if (!(await this.host.prepare("切换当前儿童"))) return;
      await workspace.selectChild(childId, true);
      requests.restore();
      if (workspace.selectedId === childId) void consents.playbackStops.read();
      return;
    }
    if (action === "grants-refresh" || action === "grants-more") {
      await workspace.refreshGrants(action === "grants-more");
      return;
    }
    if (action === "family-members-refresh" || action === "family-members-more") {
      const scope = workspace.scope();
      await Promise.all([
        this.host.familyMembers.read(action === "family-members-more"),
        action === "family-members-refresh" && this.host.invitations.read(),
      ]);
      if (
        scope &&
        workspace.matches(scope) &&
        document.activeElement === document.body &&
        !document.querySelector("dialog[open]")
      ) {
        const target =
          document.querySelector<HTMLElement>(`button[data-action="${action}"]`) ??
          document.querySelector<HTMLElement>('button[data-action="family-members-refresh"]');
        if (target && !target.matches(":disabled")) target.focus({ preventScroll: true });
      }
      return;
    }
    if (action === "family-invitations-refresh" || action === "family-invitations-more") {
      await this.host.invitations.read(action === "family-invitations-more");
      return;
    }
    if (action === "family-invite") {
      if (workspace.state.family.canInvite && (await this.host.prepare("邀请家人")))
        await this.host.inviteEditor.openCreate();
      return;
    }
    if (action === "family-invitation") {
      const row = workspace.state.family.invitations.items.find(
        (item) => item.invitationId === button.dataset.invitationId,
      );
      if (row && (await this.host.prepare("查看家庭邀请")))
        await this.host.inviteEditor.openDetail(row);
      return;
    }
    if (action === "family-invitation-recover") {
      if (this.host.inviteEditor.active || (await this.host.prepare("查询上次家庭邀请")))
        await this.host.inviteEditor.recover();
      return;
    }
    if (action === "family-invitation-copy") {
      await this.host.inviteEditor.copy();
      return;
    }
    if (action === "family-invitation-forget") {
      this.host.inviteEditor.forget();
      return;
    }
    if (action === "pending-query") {
      const pending = requests.currentPending();
      if (pending) await requests.query(pending);
      return;
    }
    if (action === "pending-finish") {
      requests.finishReview();
      return;
    }
    if (action === "grant-add") {
      if (workspace.state.newGrantEntry.enabled && (await this.host.prepare("新增协同对象配置")))
        reads.open("recipient", action, this.host.recipientLink() ?? "");
      return;
    }
    if (action === "grant-refresh-context") {
      await editor.reload();
      return;
    }
    if (action === "grant-confirm-enable" || action === "grant-confirm-revoke") {
      await editor.submitConfirmation();
      return;
    }
    if (action === "consents-open") {
      if ((await this.host.prepare("查看用途同意")) && (await workspace.revalidate()))
        reads.open("consents", action);
      return;
    }
    if (action === "consents-refresh" || action === "consents-more") {
      await workspace.refreshConsents(action === "consents-more");
      if (workspace.state.canManage) reads.open("consents", "consents-open");
      return;
    }
    if (action === "consent-create") {
      const selected = purpose(button.dataset.purpose);
      if (selected && (await this.host.prepare("查看并确认单独用途")))
        await consents.openCreate(selected);
      return;
    }
    if (action === "consent-revoke") {
      const consent = workspace.currentConsents.find(
        (item) => item.consentId === button.dataset.consentId,
      );
      if (consent && (await this.host.prepare("核对这项用途的撤回")))
        await consents.openRevoke(consent);
      return;
    }
    if (action === "consent-document" && button.dataset.consentId) {
      if (await this.host.prepare("阅读不可变同意全文"))
        await reads.document(button.dataset.consentId);
      return;
    }
    if (action === "consent-document-retry" && reads.currentDocumentId) {
      await reads.document(reads.currentDocumentId);
      return;
    }
    const grant = workspace.state.grants.items.find(
      (item) => item.grantId === button.dataset.grantId,
    );
    if (!grant || !["grant-edit", "grant-enable", "grant-revoke"].includes(action ?? "")) return;
    if (!(await this.host.prepare("核对该对象授权"))) return;
    if (action === "grant-edit") await editor.open(grant);
    else await editor.confirm(grant, action === "grant-enable" ? "enable" : "revoke");
  }
}
