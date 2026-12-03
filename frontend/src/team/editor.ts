import { readInvitationContext, readMemberInvitation } from "../member-invitations/index.ts";
import { sameSet } from "../member-invitations/primitives.ts";
import { readMember } from "../member-mutations/index.ts";
import type { Member } from "../members/contracts.ts";
import { isMemberRole } from "../members/guards.ts";
import type { TeamDialogState, TeamDraft } from "./dialog-contracts.ts";
import { renderTeamDialog } from "./dialog-view.ts";
import { accessFailure, failure, type TeamWorkspace } from "./workspace.ts";

export function localDate(value: string): string {
  const date = new Date(value);
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
}

function memberDraft(member: Member): TeamDraft {
  return {
    name: member.displayName,
    contact: "",
    role: member.role,
    resourceIds: [...member.resources],
    actions: [...member.actions],
    expiresAt: localDate(member.expiresAt),
    reason: "",
  };
}

function rebaseSelection(
  previous: readonly string[],
  draft: readonly string[],
  current: readonly string[],
): string[] {
  const original = new Set(previous);
  const selected = new Set(draft);
  return [
    ...new Set([
      ...current.filter((value) => !original.has(value) || selected.has(value)),
      ...draft.filter((value) => !original.has(value)),
    ]),
  ];
}

export class TeamEditor {
  state: TeamDialogState | null = null;
  targetId: string | null = null;
  private controller: AbortController | null = null;
  private epoch = 0;
  private returnFocus: HTMLElement | null = null;

  constructor(
    readonly workspace: TeamWorkspace,
    readonly dialog: HTMLDialogElement,
  ) {}

  render(): void {
    if (this.state) renderTeamDialog(this.dialog, this.state);
  }

  close(): void {
    this.epoch++;
    this.controller?.abort();
    this.state = null;
    this.targetId = null;
    this.dialog.close();
    this.dialog.replaceChildren();
    if (this.returnFocus?.isConnected) this.returnFocus.focus();
    this.returnFocus = null;
  }

  async open(kind: TeamDialogState["kind"], id?: string): Promise<void> {
    const orgId = this.workspace.state.selectedOrgId;
    if (!orgId || !this.workspace.session) return;
    this.close();
    this.targetId = id ?? null;
    const epoch = this.epoch;
    const controller = new AbortController();
    this.controller = controller;
    this.returnFocus =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;
    this.state = {
      kind,
      phase: "loading",
      orgId,
      orgName:
        this.workspace.state.organizations.find((value) => value.orgId === orgId)?.name ?? orgId,
      member: null,
      invitation: null,
      context: null,
      message: null,
      result: null,
      draft: {
        name: "",
        contact: "",
        role: "therapist",
        resourceIds: [],
        actions: [],
        expiresAt: localDate(new Date(this.workspace.now() + 86_400_000).toISOString()),
        reason: "",
      },
    };
    this.render();
    this.dialog.showModal();
    try {
      if (kind === "invite") {
        const context = await readInvitationContext(orgId, controller.signal);
        if (!this.current(epoch, orgId)) return;
        this.state!.context = context.data;
        this.state!.draft.resourceIds = [...context.data.resourceIds];
      } else if (kind === "revoke" && id) {
        const invitation = await readMemberInvitation(orgId, id, controller.signal);
        if (!this.current(epoch, orgId)) return;
        this.state!.invitation = invitation.data;
      } else if (id) {
        const results = await Promise.allSettled([
          readMember({ orgId, membershipId: id, signal: controller.signal }),
          kind === "edit" ? readInvitationContext(orgId, controller.signal) : Promise.resolve(null),
        ]);
        if (!this.current(epoch, orgId)) return;
        const [member, context] = results;
        if (member?.status !== "fulfilled") throw member?.reason;
        this.state!.member = member.value.data;
        this.state!.draft = memberDraft(member.value.data);
        if (context?.status === "fulfilled" && context.value)
          this.state!.context = context.value.data;
        else if (context?.status === "rejected")
          this.state!.message =
            "授予政策读取失败，仍可按现有范围缩减权限。" + failure(context.reason);
      }
      if (!this.current(epoch, orgId)) return;
      this.state!.phase = "ready";
    } catch (error: unknown) {
      if (!this.current(epoch, orgId) || controller.signal.aborted) return;
      if (accessFailure(error)) {
        this.close();
        this.workspace.reject(error);
        return;
      }
      this.state!.phase = "error";
      this.state!.message = failure(error);
    }
    this.render();
  }

  adoptCurrent(member: Member): void {
    const state = this.state;
    if (
      !state?.member ||
      state.member.membershipId !== member.membershipId ||
      state.orgId !== member.orgId
    )
      return;
    const previous = state.member;
    const draft = state.draft;
    if (draft.role === previous.role) draft.role = member.role;
    draft.resourceIds = rebaseSelection(previous.resources, draft.resourceIds, member.resources);
    draft.actions = rebaseSelection(previous.actions, draft.actions, member.actions);
    if (draft.expiresAt === localDate(previous.expiresAt))
      draft.expiresAt = localDate(member.expiresAt);
    draft.name = member.displayName;
    state.member = member;
  }

  private current(epoch: number, orgId: string): boolean {
    return (
      epoch === this.epoch && this.state !== null && this.workspace.state.selectedOrgId === orgId
    );
  }

  input(target: EventTarget | null): void {
    if (!this.state || !["ready", "error"].includes(this.state.phase)) return;
    if (!(
      target instanceof HTMLInputElement ||
      target instanceof HTMLSelectElement ||
      target instanceof HTMLTextAreaElement
    ))
      return;
    const draft = this.state.draft;
    if (target.name === "role" && isMemberRole(target.value)) {
      if (draft.role === target.value) return;
      draft.role = target.value;
      const rule = this.state.context?.policy.rules.find((value) => value.role === draft.role);
      draft.actions = draft.actions.filter((value) => rule?.actions.includes(value));
      this.render();
    } else if (target.name === "actions" || target.name === "resourceIds") {
      const name = target.name;
      const selected = [
        ...this.dialog.querySelectorAll<HTMLInputElement>(`input[name="${name}"]:checked`),
      ].map((value) => value.value);
      if (sameSet(draft[name], selected)) return;
      draft[name] = selected;
      if (this.state.kind === "edit") this.render();
    } else if (
      target.name === "name" ||
      target.name === "contact" ||
      target.name === "expiresAt" ||
      target.name === "reason"
    )
      draft[target.name] = target.value;
  }
}
