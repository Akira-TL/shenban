import "./styles.css";
import "./dialog.css";
import "./page.css";
import { readInvitationContext } from "../member-invitations/index.ts";
import { readMember } from "../member-mutations/index.ts";
import { TeamAudit } from "./audit.ts";
import { TeamEditor } from "./editor.ts";
import { TeamMutations } from "./mutations.ts";
import { TeamOperationReview } from "./review.ts";
import { renderTeam } from "./view.ts";
import { accessFailure, failure, TeamWorkspace } from "./workspace.ts";

const root = document.querySelector<HTMLElement>("#team-app");
const dialog = document.querySelector<HTMLDialogElement>("#team-dialog");
const recovery = document.querySelector<HTMLElement>("#team-recovery");
if (!root || !dialog || !recovery) throw new Error("成员页面入口不完整");

class TeamPage {
  private readonly workspace = new TeamWorkspace(
    () => this.render(),
    () => this.identityChanged(),
  );
  private readonly editor = new TeamEditor(this.workspace, dialog!);
  private readonly mutations = new TeamMutations(this.workspace, this.editor);
  private readonly audit = new TeamAudit(this.workspace, dialog!);
  private readonly review = new TeamOperationReview(
    this.workspace,
    dialog!,
    (operation) => this.mutations.finishTracking(operation),
    () => this.closeDialog(),
  );
  private timer: ReturnType<typeof setTimeout> | null = null;
  private dirty = false;
  private lastActor: string | null = null;

  constructor() {
    document.addEventListener("click", (event) => void this.click(event));
    document.addEventListener("submit", (event) => {
      if (!(event.target instanceof HTMLFormElement) || event.target.id !== "team-mutation-form")
        return;
      event.preventDefault();
      void this.mutations.submit();
    });
    document.addEventListener("input", (event) => {
      if (event.target instanceof HTMLElement && dialog!.contains(event.target)) this.dirty = true;
      this.editor.input(event.target);
      if (event.target instanceof HTMLInputElement && event.target.id === "team-query") {
        this.workspace.state.filters.q = event.target.value;
        if (this.timer) clearTimeout(this.timer);
        this.timer = setTimeout(() => {
          this.workspace.resetPaging();
          void this.workspace.load();
        }, 300);
      }
    });
    document.addEventListener("change", (event) => void this.change(event));
    dialog!.addEventListener("cancel", (event) => {
      event.preventDefault();
      this.closeDialog();
    });
    window.addEventListener("beforeunload", (event) => {
      if (
        (this.dirty && this.editor.state && this.editor.state.phase !== "complete") ||
        this.mutations.pending
      ) {
        event.preventDefault();
        event.returnValue = "";
      }
    });
    window.addEventListener("pagehide", () => this.suspend());
    window.addEventListener("pageshow", (event) => {
      if (event.persisted) void this.boot();
    });
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) this.suspend();
      else void this.boot();
    });
    window.addEventListener("offline", () => {
      this.suspend();
      this.workspace.state.phase = "error";
      this.workspace.state.notice = {
        kind: "error",
        message: "网络连接已中断，已隐藏成员资料。恢复后请重新读取。",
      };
      this.render();
    });
    window.addEventListener("online", () => void this.boot());
    this.render();
    void this.boot();
  }

  private render(): void {
    renderTeam(root!, this.workspace.state);
    recovery!.hidden =
      (!this.mutations?.pending && !this.mutations?.otherPending) ||
      this.workspace.state.phase !== "ready";
    recovery!.replaceChildren();
    if (!recovery!.hidden) {
      const text = document.createElement("p");
      if (!this.mutations.pending) {
        text.textContent = `其他机构还有${this.mutations.otherPending}项请求待核对，切换至原机构后可查询；当前机构可继续使用。`;
        recovery!.append(text);
        return;
      }
      text.textContent = "本机构有提交标识待核对。关闭页面不会撤回已提交的请求。";
      const operation = document.createElement("code");
      operation.textContent = this.mutations.pending.operationId;
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.action = "recover-pending";
      button.className = "team-button";
      button.textContent = "查询原操作";
      recovery!.append(text, operation, button);
      const review = document.createElement("button");
      review.type = "button";
      review.dataset.action = "review-pending";
      review.className = "team-button";
      review.textContent = "重新读取后结束核对";
      review.disabled = this.workspace.state.busy;
      recovery!.append(review);
      if (this.mutations.canRetry()) {
        const retry = document.createElement("button");
        retry.type = "button";
        retry.dataset.action = "retry-pending";
        retry.className = "team-button";
        retry.textContent = "使用原内容重试";
        recovery!.append(retry);
      }
    }
  }

  private identityChanged(): void {
    this.review?.cancel();
    this.editor?.close();
    this.audit?.close();
    this.mutations?.loseIdentity();
    this.dirty = false;
  }

  private suspend(): void {
    this.review.cancel();
    if (this.timer) clearTimeout(this.timer);
    this.mutations.suspend();
    this.editor.close();
    this.audit.close();
    this.dirty = false;
    this.workspace.suspend();
  }

  private async boot(): Promise<void> {
    await this.workspace.boot();
    const actor = this.workspace.session?.data.userId ?? null;
    if (this.lastActor && this.lastActor !== actor) this.identityChanged();
    this.lastActor = actor;
    this.mutations.restore();
    this.render();
  }

  private closeDialog(): void {
    this.review.cancel();
    if (this.editor.state) {
      if (this.editor.state.phase === "submitting") this.mutations.suspend();
      this.editor.close();
    } else this.audit.close();
    this.dirty = false;
    this.render();
  }

  private async change(event: Event): Promise<void> {
    const target = event.target;
    if (!(target instanceof HTMLSelectElement)) return;
    if (dialog!.contains(target)) {
      this.editor.input(target);
      this.dirty = true;
      return;
    }
    if (this.workspace.state.busy) return;
    if (target.id === "team-org") {
      const orgId = target.value;
      this.closeDialog();
      await this.workspace.select(orgId);
      this.mutations.restore();
    } else if (target.id === "team-role" || target.id === "team-status") {
      this.workspace.state.filters[target.id === "team-role" ? "role" : "status"] = target.value;
      this.workspace.resetPaging();
      await this.workspace.load();
    }
  }

  private async click(event: MouseEvent): Promise<void> {
    const element =
      event.target instanceof Element ? event.target.closest<HTMLElement>("[data-action]") : null;
    if (!element || (element instanceof HTMLButtonElement && element.disabled)) return;
    const action = element.dataset.action;
    const id = element.dataset.id;
    try {
      if (action === "login") {
        location.assign("/account?next=%2Fteam");
        return;
      }
      if (action === "dialog-close") {
        this.closeDialog();
        return;
      }
      if (action === "review-pending") {
        const pending = this.mutations.pending;
        if (pending) {
          this.closeDialog();
          await this.review.open(pending);
        }
        return;
      }
      if (action === "finish-pending") {
        await this.review.finish();
        return;
      }
      if (action === "dialog-query" || action === "recover-pending") {
        await this.mutations.query();
        return;
      }
      if (action === "dialog-retry" || action === "retry-pending") {
        if (!(await this.workspace.revalidate())) return;
        await this.mutations.retry();
        return;
      }
      if (action === "dialog-reload") {
        await this.reloadDialog();
        return;
      }
      if (action === "audit-more") {
        await this.audit.load();
        return;
      }
      if (this.workspace.state.busy) return;
      if (action === "refresh") {
        await this.boot();
        return;
      }
      if (action === "more-organizations") {
        await this.workspace.moreOrganizations();
        return;
      }
      if (action === "previous" || action === "next") {
        await this.workspace.paginate(action === "next");
        return;
      }
      if (action === "tab-members" || action === "tab-invitations") {
        this.workspace.state.tab = action === "tab-members" ? "members" : "invitations";
        this.workspace.state.filters.status = "";
        this.workspace.resetPaging();
        await this.workspace.load();
        return;
      }
      if (
        [
          "audit",
          "invite",
          "edit-member",
          "toggle-member",
          "revoke-invitation",
          "reinvite",
          "show-member",
        ].includes(action ?? "")
      ) {
        if (!(await this.workspace.revalidate())) return;
        const needed =
          action === "audit"
            ? "audit"
            : ["invite", "revoke-invitation", "reinvite"].includes(action ?? "")
              ? "invite"
              : ["edit-member", "toggle-member"].includes(action ?? "")
                ? "update"
                : null;
        if (needed && !this.workspace.state.permissions[needed]) {
          this.workspace.state.notice = { kind: "error", message: "当前账号没有此项操作的授权。" };
          this.render();
          return;
        }
      }
      if (action === "audit") {
        this.editor.close();
        await this.audit.open();
        return;
      }
      this.dirty = false;
      if (action === "invite") {
        this.audit.close();
        await this.editor.open("invite");
      } else if (action === "edit-member" && id) await this.editor.open("edit", id);
      else if (action === "toggle-member" && id) await this.editor.open("toggle", id);
      else if (action === "revoke-invitation" && id) await this.editor.open("revoke", id);
      else if (action === "reinvite" && id) {
        const previous = this.workspace.state.invitations.find(
          (value) => value.invitationId === id,
        );
        await this.editor.open("invite");
        if (previous && this.editor.state?.phase === "ready") {
          this.editor.state.draft.name = previous.name;
          this.editor.state.draft.role = previous.role;
          this.editor.state.draft.actions = [...previous.scopes];
          this.editor.state.draft.resourceIds = [...previous.resourceIds];
          this.editor.state.message = "请重新确认收件账号和当前范围，重新邀请会创建新的邀请。";
          this.editor.render();
        }
      } else if (action === "show-member" && id) await this.editor.open("details", id);
    } catch (error: unknown) {
      this.workspace.state.notice = { kind: "error", message: failure(error) };
      this.render();
    }
  }

  private async reloadDialog(): Promise<void> {
    const state = this.editor.state;
    if (!state || state.phase === "submitting" || this.mutations.pending) return;
    if (!state.member) {
      await this.editor.open(state.kind, this.editor.targetId ?? state.invitation?.invitationId);
      return;
    }
    try {
      const [current, context] = await Promise.allSettled([
        readMember({ orgId: state.orgId, membershipId: state.member.membershipId }),
        state.kind === "edit" ? readInvitationContext(state.orgId) : Promise.resolve(null),
      ]);
      if (this.editor.state !== state || this.workspace.state.selectedOrgId !== state.orgId) return;
      if (current.status === "rejected") throw current.reason;
      const member = current.value.data;
      if (member.revision < state.member.revision) return;
      if (state.kind === "edit")
        state.context = context.status === "fulfilled" ? (context.value?.data ?? null) : null;
      this.editor.adoptCurrent(member);
      state.phase = "ready";
      state.message =
        context.status === "rejected"
          ? `已读取版本${member.revision}。授予政策暂不可用。`
          : `已读取版本${member.revision}。请对照当前权限和待保存的修改。`;
    } catch (error: unknown) {
      if (accessFailure(error)) {
        this.editor.close();
        this.workspace.reject(error);
        return;
      }
      state.message = failure(error);
    }
    this.editor.render();
  }
}

new TeamPage();
