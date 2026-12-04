import { buildFamilyPage } from "../view/index.ts";
import { isUuid } from "../../children/contracts.ts";
import { parseChildSelection } from "../../child-context/selection.ts";
import { watchOfflineInvalidation } from "../../child-context/offline-access.ts";
import { FamilyWorkspace } from "../flow/workspace.ts";
import { failureMessage, failureStatus } from "../flow/state.ts";
import { FamilyDialog } from "./dialog.ts";
import { GrantRequests } from "./requests.ts";
import { GrantEditor } from "./editor.ts";
import { FamilyReadDialogs } from "./read-dialogs.ts";
import { FamilyConsentEditor } from "./consents/index.ts";
import { bindFamilyEvents } from "./events.ts";
import { FamilyActions } from "./actions.ts";
import { childFromLocation, FamilySwitchGuard, incomingRecipient } from "./navigation.ts";
import { renderFamilyRecovery } from "./recovery-view.ts";
import { FamilyMembersFlow } from "../family-members/flow.ts";
import { FamilyInvitationList } from "../family-invitations/list.ts";
import { FamilyInvitationEditor } from "../family-invitations/editor.ts";
import {
  FamilyRevocationEditor,
  FAMILY_REVOCATION_FORM_ID,
  FAMILY_REVOCATION_QUERY_ACTION,
} from "../family-revocations/index.ts";

export class FamilyPage {
  readonly workspace: FamilyWorkspace;
  readonly dialog: FamilyDialog;
  readonly requests: GrantRequests;
  readonly editor: GrantEditor;
  readonly reads: FamilyReadDialogs;
  readonly consents: FamilyConsentEditor;
  readonly familyMembers: FamilyMembersFlow;
  readonly invitations: FamilyInvitationList;
  readonly inviteEditor: FamilyInvitationEditor;
  readonly revocations: FamilyRevocationEditor;
  private readonly root: HTMLElement;
  private readonly switcher: FamilySwitchGuard;
  private readonly actions: FamilyActions;
  private channel: BroadcastChannel | null = null;
  private clearing = false;
  private bootGeneration = 0;
  private incomingConsumed: string | null = null;
  private stableLocation = location.pathname + location.search;

  constructor(root: HTMLElement, dialogs: HTMLElement) {
    this.root = root;
    this.dialog = new FamilyDialog(dialogs);
    this.switcher = new FamilySwitchGuard(dialogs);
    this.workspace = new FamilyWorkspace(
      () => this.render(),
      () => this.invalidate(),
      childFromLocation(),
      (childId) => this.channel?.postMessage({ type: "child-selection", childId }),
    );
    this.familyMembers = new FamilyMembersFlow(this.workspace);
    this.invitations = new FamilyInvitationList(this.workspace);
    this.inviteEditor = new FamilyInvitationEditor(
      this.workspace,
      this.dialog,
      this.invitations,
      () => this.render(),
    );
    this.requests = new GrantRequests(this.workspace, () => this.render());
    this.revocations = new FamilyRevocationEditor(
      this.workspace,
      this.dialog,
      async () => {
        await Promise.all([this.invitations.read(), this.familyMembers.read()]);
      },
      () => this.render(),
    );
    this.editor = new GrantEditor(this.workspace, this.dialog, this.requests);
    this.reads = new FamilyReadDialogs(this.workspace, this.dialog, this.editor);
    this.consents = new FamilyConsentEditor(this.workspace, this.dialog, () => this.render());
    this.actions = new FamilyActions({
      workspace: this.workspace,
      editor: this.editor,
      reads: this.reads,
      consents: this.consents,
      requests: this.requests,
      familyMembers: this.familyMembers,
      invitations: this.invitations,
      inviteEditor: this.inviteEditor,
      revocations: this.revocations,
      prepare: (destination) => this.prepare(destination),
      closeEditors: () => this.closeEditors(),
      boot: () => this.boot(),
      recipientLink: () => incomingRecipient(),
    });
    bindFamilyEvents({
      click: (event) => this.click(event),
      submit: (event) => this.submit(event),
      input: (event) => this.input(event),
      change: (event) => this.input(event),
      suspend: () => this.workspace.suspend(),
      resume: () => void this.boot(),
      dirty: () =>
        this.dirty ||
        this.writing ||
        Boolean(this.requests.currentPending()) ||
        this.consents.hasPending ||
        Boolean(this.inviteEditor.pending) ||
        Boolean(this.revocations.pending),
      locationChanged: () => void this.changeLocation(),
    });
    watchOfflineInvalidation((childId) => {
      if (childId === null) this.consents.suspend();
    });
    try {
      this.channel = new BroadcastChannel("shenban.child-context");
      this.channel.addEventListener("message", (event: MessageEvent<unknown>) => {
        const selection = event.origin === location.origin ? parseChildSelection(event.data) : null;
        if (!selection || (selection.childId !== null && !isUuid(selection.childId))) return;
        if (selection.childId === this.workspace.selectedId) return;
        void this.perform(async () => {
          if (!(await this.prepare("同步另一页面选择的儿童"))) return;
          this.workspace.selectedId = selection.childId;
          const url = new URL(location.href);
          if (selection.childId === null) url.searchParams.delete("childId");
          else url.searchParams.set("childId", selection.childId);
          history.replaceState(null, "", url.pathname + url.search);
          if (document.hidden) this.workspace.suspend();
          else await this.boot();
        });
      });
    } catch {
      this.channel = null;
    }
    this.render();
    void this.boot();
  }

  private get dirty(): boolean {
    return (
      this.editor.dirty || this.consents.dirty || this.inviteEditor.dirty || this.revocations.dirty
    );
  }

  private get writing(): boolean {
    return (
      this.requests.active ||
      (this.consents.busy && this.consents.hasPending) ||
      (this.inviteEditor.busy && Boolean(this.inviteEditor.pending)) ||
      (this.revocations.busy && Boolean(this.revocations.pending))
    );
  }

  private closeEditors(): void {
    this.clearing = true;
    try {
      this.requests.stopWaiting();
      this.reads.close(false);
      this.editor.close(false);
      this.consents.close(false);
      this.inviteEditor.close(false);
      this.revocations.close(false);
    } finally {
      this.clearing = false;
    }
  }

  private async prepare(destination: string): Promise<boolean> {
    if (!(await this.switcher.confirm(this.dirty || this.writing, this.writing, destination)))
      return false;
    this.closeEditors();
    return true;
  }

  private invalidate(): void {
    this.clearing = true;
    try {
      this.switcher?.cancel();
      this.reads?.close(false);
      this.editor?.close(false);
      this.consents?.suspend();
      this.requests?.suspend();
      this.familyMembers?.suspend();
      this.inviteEditor?.close(false);
      this.invitations?.suspend();
      this.revocations?.suspend();
    } finally {
      this.clearing = false;
    }
  }

  private async boot(): Promise<void> {
    const generation = ++this.bootGeneration;
    await this.workspace.boot();
    if (generation !== this.bootGeneration) return;
    this.requests.restore();
    void this.consents.playbackStops.read();
    this.stableLocation = location.pathname + location.search;
    await this.perform(async () => {
      if (!this.workspace.scope()) return;
      const incoming = incomingRecipient();
      if (!incoming || incoming === this.incomingConsumed) return;
      if (
        this.requests.currentPending() ||
        this.consents.hasPending ||
        this.inviteEditor.pending ||
        this.revocations.pending
      ) {
        this.workspace.patch({
          notice: { tone: "info", message: "收到协同链接；请先核对原提交，再打开新增对象。" },
        });
        return;
      }
      this.incomingConsumed = incoming;
      this.closeEditors();
      this.reads.open("recipient", "grant-add", incoming);
      await this.reads.lookup();
    });
  }

  private async changeLocation(): Promise<void> {
    const desired = childFromLocation();
    if (!(await this.prepare("切换当前页面上下文"))) {
      history.pushState(null, "", this.stableLocation);
      return;
    }
    this.workspace.selectedId = desired;
    await this.boot();
  }

  private input(event: Event): void {
    this.reads.input(event.target);
    this.editor.input(event.target);
    this.consents.input(event.target);
    this.inviteEditor.input(event.target);
    this.revocations.input(event.target);
  }

  private submit(event: SubmitEvent): void {
    if (!(event.target instanceof HTMLFormElement)) return;
    const id = event.target.id;
    if (
      ![
        "family-range-form",
        "family-recipient-form",
        "family-consent-write-form",
        "family-invitation-create-form",
        FAMILY_REVOCATION_FORM_ID,
      ].includes(id)
    )
      return;
    event.preventDefault();
    void this.perform(async () => {
      if (id === "family-consent-write-form") await this.consents.submit();
      else if (id === "family-invitation-create-form") await this.inviteEditor.submit();
      else if (id === FAMILY_REVOCATION_FORM_ID) await this.revocations.submit();
      else if (id === "family-range-form" && !this.consents.busy) await this.editor.submit();
      else if (id === "family-recipient-form") await this.reads.lookup();
    });
  }

  private async perform(action: () => Promise<void>): Promise<void> {
    const scope = this.workspace.scope();
    const actor = this.workspace.session?.data.userId;
    try {
      await action();
    } catch (error: unknown) {
      if (scope && !this.workspace.matches(scope)) return;
      if (!scope && actor !== this.workspace.session?.data.userId) return;
      if (failureStatus(error) === 401) this.workspace.reject(error);
      else if (![403, 404].includes(failureStatus(error)) || (await this.workspace.revalidate())) {
        if (!scope || this.workspace.matches(scope))
          this.workspace.patch({ notice: { tone: "error", message: failureMessage(error) } });
      }
    }
  }

  private click(event: MouseEvent): void {
    const button =
      event.target instanceof Element ? event.target.closest<HTMLElement>("[data-action]") : null;
    if (
      !button?.isConnected ||
      button.matches(":disabled") ||
      !(this.root.contains(button) || this.dialog.element?.contains(button))
    )
      return;
    void this.perform(async () => {
      await this.actions.handle(button);
      this.stableLocation = location.pathname + location.search;
    });
  }

  render(): void {
    if (this.clearing) return;
    const active = document.activeElement;
    const point =
      active instanceof HTMLElement && this.root.contains(active)
        ? {
            id: active.id,
            action: active.dataset.action,
            childId: active.dataset.childId,
            grantId: active.dataset.grantId,
          }
        : null;
    const scroll = this.root.querySelector(".family-main")?.scrollTop ?? 0;
    this.root.replaceChildren(
      buildFamilyPage({
        ...this.workspace.state,
        busy:
          this.workspace.state.busy ||
          Boolean(this.consents?.busy) ||
          Boolean(this.inviteEditor?.busy) ||
          Boolean(this.revocations?.busy),
      }),
    );
    const main = this.root.querySelector<HTMLElement>(".family-main");
    if (main) main.scrollTop = scroll;
    if (this.consents)
      renderFamilyRecovery(this.root, this.workspace, this.requests, this.consents);
    this.reads?.render();
    this.editor?.render();
    this.consents?.render();
    this.inviteEditor?.render();
    this.revocations?.render();
    const restores = [
      {
        pending: this.inviteEditor?.pending,
        action: "family-invitation-recover",
        label: "核对上次创建的家庭邀请",
        busy: this.inviteEditor?.busy,
      },
      {
        pending: this.revocations?.pending,
        action: FAMILY_REVOCATION_QUERY_ACTION,
        label: "核对上次家庭撤销操作",
        busy: this.revocations?.busy,
      },
    ];
    for (const restore of restores) {
      if (!restore.pending) continue;
      const panel = document.createElement("aside");
      panel.className = "family-feedback";
      panel.setAttribute("role", "status");
      const query = document.createElement("button");
      query.className = "family-button family-button-quiet";
      query.type = "button";
      query.dataset.action = restore.action;
      query.disabled = Boolean(restore.busy);
      query.textContent = restore.label;
      panel.append(query);
      main?.prepend(panel);
    }
    if (point && !this.dialog.element?.open) {
      const candidates = point.id
        ? this.root.querySelectorAll<HTMLElement>(`#${CSS.escape(point.id)}`)
        : this.root.querySelectorAll<HTMLElement>("[data-action]");
      const target = [...candidates].find(
        (node) =>
          point.id ||
          (node.dataset.action === point.action &&
            node.dataset.childId === point.childId &&
            node.dataset.grantId === point.grantId),
      );
      if (target && !target.matches(":disabled")) target.focus({ preventScroll: true });
    }
    this.familyMembers?.ensure();
    this.invitations?.ensure();
  }
}
