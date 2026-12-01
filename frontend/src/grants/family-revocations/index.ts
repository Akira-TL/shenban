import type { FamilyDialog } from "../controller/dialog.ts";
import type { FamilyInvitation } from "../family-invitations/contracts.ts";
import { isFamilyInvitation } from "../family-invitations/guards.ts";
import type { FamilyMember } from "../family-members/contracts.ts";
import { isFamilyMember } from "../family-members/guards.ts";
import type { FamilyWorkspace } from "../flow/workspace.ts";
import { RevocationFlow } from "./flow.ts";
import type { PendingRevocation, RevocationForm } from "./model.ts";
import { idOf, kindOf } from "./model.ts";
import {
  dialogId,
  FAMILY_REVOCATION_FORM_ID,
  FAMILY_REVOCATION_QUERY_ACTION,
  revocationDialog,
  updateControls,
} from "./view.ts";
import "./view.css";

export { FAMILY_REVOCATION_FORM_ID, FAMILY_REVOCATION_QUERY_ACTION } from "./view.ts";
export type { PendingRevocation } from "./model.ts";

export class FamilyRevocationEditor {
  private readonly flow: RevocationFlow;
  private readonly workspace: FamilyWorkspace;
  private readonly dialog: FamilyDialog;
  private opener: HTMLElement | null = null;
  private shown: RevocationForm | null = null;
  private version = 0;
  private rendered = -1;
  private restore = true;

  constructor(
    workspace: FamilyWorkspace,
    dialog: FamilyDialog,
    onReload: () => Promise<void>,
    changed: () => void,
  ) {
    this.workspace = workspace;
    this.dialog = dialog;
    this.flow = new RevocationFlow(
      workspace,
      onReload,
      () => {
        this.version++;
        this.render();
        changed();
      },
      (form) => this.dialog.element?.id === dialogId(form.target) && this.dialog.element.open,
    );
  }

  get active(): boolean {
    return this.flow.state !== null;
  }
  get dirty(): boolean {
    const form = this.flow.state;
    return Boolean(form && (form.reason || form.confirmed));
  }
  get busy(): boolean {
    return this.flow.busy;
  }
  get pending(): PendingRevocation | null {
    return this.flow.pending;
  }

  private capture(): void {
    this.opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  }

  openMember(member: FamilyMember): void {
    if (this.busy) return;
    if (!isFamilyMember(member)) {
      this.workspace.patch({
        notice: { tone: "error", message: "成员资料不完整，请刷新家庭成员列表。" },
      });
      return;
    }
    this.capture();
    this.flow.open(member);
  }

  openInvitation(invitation: FamilyInvitation): void {
    if (this.busy) return;
    if (!isFamilyInvitation(invitation)) {
      this.workspace.patch({
        notice: { tone: "error", message: "邀请资料不完整，请刷新家庭邀请列表。" },
      });
      return;
    }
    this.capture();
    this.flow.open(invitation);
  }

  async submit(): Promise<void> {
    const form = this.flow.state;
    if (form && this.dialog.element?.open && this.dialog.element.id === dialogId(form.target))
      await this.flow.submit();
  }

  async queryPending(): Promise<void> {
    if (!this.active && this.dialog.element?.open) return;
    if (!this.active) this.capture();
    await this.flow.queryPending();
  }

  input(target: EventTarget | null): void {
    const draft = this.flow.state;
    if (
      !draft ||
      this.busy ||
      !(target instanceof HTMLTextAreaElement || target instanceof HTMLInputElement) ||
      target.disabled ||
      target.form?.id !== FAMILY_REVOCATION_FORM_ID ||
      !this.dialog.element?.open ||
      !this.dialog.element.contains(target)
    )
      return;
    if (target instanceof HTMLTextAreaElement && target.name === "reason")
      draft.reason = target.value;
    else if (target instanceof HTMLInputElement && target.name === "confirmed")
      draft.confirmed = target.checked;
    else return;
    updateControls(target.form, draft, false, this.workspace.now());
  }

  private focusTarget(form: RevocationForm, opener: HTMLElement | null): HTMLElement | null {
    if (!this.workspace.matches(form.scope)) return null;
    const trigger = opener?.closest<HTMLElement>("[data-action]");
    if (trigger?.isConnected && !trigger.matches(":disabled")) return trigger;
    if (trigger?.dataset.action === FAMILY_REVOCATION_QUERY_ACTION) {
      const query = document.querySelector<HTMLElement>(
        `[data-action="${FAMILY_REVOCATION_QUERY_ACTION}"]:enabled`,
      );
      if (query) return query;
    }
    const member = kindOf(form.target) === "relationship";
    const action = member ? "family-member-revoke" : "family-invitation-revoke";
    const id = member ? "data-relationship-id" : "data-invitation-id";
    const child = `[data-child-id="${CSS.escape(form.scope.childId)}"]`;
    return (
      document.querySelector<HTMLElement>(
        `[data-action="${action}"]${child}[${id}="${CSS.escape(idOf(form.target))}"]:enabled`,
      ) ??
      document.querySelector<HTMLElement>(
        member
          ? '[data-action="family-members-refresh"]:enabled'
          : '[data-action="family-invitations-refresh"]:enabled, [data-action="family-invite"]:enabled',
      )
    );
  }

  close(restore = true): void {
    this.restore = restore;
    this.flow.close();
    this.render();
    this.restore = true;
    this.opener = null;
  }

  suspend(): void {
    this.close(false);
  }

  render(): void {
    const form = this.flow.state;
    const current = this.dialog.element;
    if (!form) {
      if (this.shown && current?.id === dialogId(this.shown.target)) {
        const reason = current.querySelector<HTMLTextAreaElement>("textarea");
        if (reason) reason.value = "";
        this.dialog.close(this.restore);
      }
      this.shown = null;
      return;
    }
    if (this.shown === form && (!current?.open || current.id !== dialogId(form.target))) {
      this.suspend();
      return;
    }
    if (this.shown === form && this.rendered === this.version) {
      const fields = current?.querySelector("form");
      if (fields) updateControls(fields, form, this.busy, this.workspace.now());
      return;
    }
    const next = revocationDialog(form, this.busy, this.workspace.now());
    this.rendered = this.version;
    if (this.shown === form) {
      this.dialog.update(next);
      return;
    }
    this.shown = form;
    const opener = this.opener;
    next.addEventListener("close", () => {
      if (this.shown === form) this.suspend();
    });
    this.dialog.show(
      next,
      () => this.focusTarget(form, opener),
      () => this.close(),
    );
  }
}
