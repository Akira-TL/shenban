import { MemberInvitationError } from "../../member-invitations/http.ts";
import { readFamilyInvitationContext, readFamilyInvitationPage } from "./client.ts";
import type {
  FamilyInvitation,
  FamilyInvitationBinding,
  FamilyInvitationContextReply,
} from "./contracts.ts";
import type { FamilyWorkspace } from "../flow/workspace.ts";
import { collection, failureMessage, failureStatus } from "../flow/state.ts";
import type { FamilyScope } from "../flow/state.ts";
import { uniqueIds } from "../api/primitives.ts";

export function invitationBinding(
  workspace: FamilyWorkspace,
  scope: FamilyScope,
): FamilyInvitationBinding {
  const child = workspace.state.selectedChild;
  if (!workspace.matches(scope) || !child || child.childId !== scope.childId)
    throw new Error("请重新选择要管理邀请的孩子。");
  return {
    childId: child.childId,
    familyId: child.ownerFamilyId,
    guardianId: scope.userId,
    relationshipId: scope.relationshipId,
    relationshipRevision: scope.relationshipRevision,
    timezone: workspace.timezone,
    dataOrigin: child.dataOrigin,
  };
}

export class FamilyInvitationList {
  private readonly workspace: FamilyWorkspace;
  private cursor: string | null = null;
  private request: AbortController | null = null;
  private timer: ReturnType<typeof setTimeout> | undefined;
  private generation = 0;
  private scheduled = false;
  context: FamilyInvitationContextReply | null = null;

  constructor(workspace: FamilyWorkspace) {
    this.workspace = workspace;
  }

  suspend(): void {
    this.generation++;
    this.request?.abort();
    this.request = null;
    this.cursor = null;
    this.context = null;
    this.scheduled = false;
    clearTimeout(this.timer);
  }

  ensure(): void {
    const scope = this.workspace.scope();
    if (
      !scope ||
      this.scheduled ||
      this.request ||
      this.workspace.state.family.invitations.phase !== "stale"
    )
      return;
    this.scheduled = true;
    const generation = this.generation;
    queueMicrotask(() => {
      if (generation !== this.generation) return;
      this.scheduled = false;
      if (this.workspace.matches(scope)) void this.read();
    });
  }

  async read(append = false): Promise<void> {
    const scope = this.workspace.scope();
    const previous = this.workspace.state.family.invitations;
    if (!scope || (append && (!this.cursor || !previous.hasMore || this.request))) return;
    const controller = new AbortController();
    this.request?.abort();
    this.request = controller;
    const generation = ++this.generation;
    this.scheduled = false;
    clearTimeout(this.timer);
    const current = () => generation === this.generation && this.workspace.matches(scope);
    const cursor = append ? (this.cursor ?? undefined) : undefined;
    const selection = { ...invitationBinding(this.workspace, scope), signal: controller.signal };
    if (!append) this.context = null;
    this.workspace.patch({
      family: {
        ...this.workspace.state.family,
        canInvite: append && this.workspace.state.family.canInvite,
        invitationUnavailableReason: append
          ? this.workspace.state.family.invitationUnavailableReason
          : "正在核对邀请资格…",
        invitations: append
          ? { ...previous, loadingMore: true, error: null }
          : collection("loading"),
      },
    });
    try {
      const [policy, page] = await Promise.allSettled([
        readFamilyInvitationContext(selection),
        readFamilyInvitationPage({ ...selection, cursor }),
      ]);
      if (!current()) return;
      for (const result of [policy, page]) {
        if (
          result.status === "rejected" &&
          (failureStatus(result.reason) === 401 ||
            (result.reason instanceof MemberInvitationError && result.reason.kind === "contract"))
        ) {
          this.workspace.reject(result.reason);
          return;
        }
      }
      if (!(await this.workspace.revalidate()) || !current()) return;
      this.context = policy.status === "fulfilled" ? policy.value : null;
      if (this.context) this.workspace.observe(this.context.meta.serverTime);
      const allowed =
        !!this.context?.data.available &&
        this.context.data.rules.some(
          (rule) => rule.role === "co_guardian" && rule.actions.includes("child.read"),
        );
      const reason = allowed
        ? null
        : policy.status === "rejected"
          ? failureMessage(policy.reason)
          : (this.context?.data.reason ?? "当前家庭政策尚未开放共同监护邀请。");
      let items: readonly FamilyInvitation[] = [];
      if (page.status === "fulfilled") {
        items = append ? [...previous.items, ...page.value.data] : page.value.data;
        if (!uniqueIds(items.map((row) => row.invitationId)))
          throw new MemberInvitationError("家庭邀请列表发生变化，请从第一页重新读取。", {
            kind: "contract",
          });
        this.workspace.observe(page.value.meta.serverTime);
        this.cursor = page.value.meta.nextCursor;
      } else this.cursor = null;
      this.workspace.patch({
        family: {
          ...this.workspace.state.family,
          canInvite: allowed,
          invitationUnavailableReason: reason,
          invitations: {
            phase: page.status === "rejected" ? "error" : items.length ? "ready" : "empty",
            items,
            hasMore: this.cursor !== null,
            loadingMore: false,
            error: page.status === "rejected" ? "暂时无法读取家庭邀请记录。" : null,
          },
        },
      });
      this.arm(scope, items);
    } catch (error: unknown) {
      if (current()) this.workspace.reject(error);
    } finally {
      if (this.request === controller) this.request = null;
    }
  }

  private arm(scope: FamilyScope, items: readonly FamilyInvitation[]): void {
    clearTimeout(this.timer);
    const deadlines = items
      .filter((item) => item.status === "invited")
      .map((item) => item.expiresAt);
    if (this.context?.data.validUntil) deadlines.push(this.context.data.validUntil);
    const now = this.workspace.now();
    const next = Math.min(...deadlines.map(Date.parse).filter((time) => time > now));
    if (Number.isFinite(next))
      this.timer = setTimeout(
        () => {
          if (this.workspace.matches(scope)) void this.read();
        },
        Math.min(next - now + 40, 2147483647),
      );
  }
}
