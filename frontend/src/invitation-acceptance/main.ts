import "@fontsource-variable/noto-sans-sc";
import "./styles.css";
import { AccountError, restoreSession } from "../account/api.ts";
import {
  acceptMemberInvitation,
  MemberInvitationError,
  readInvitationAcceptanceOperation,
} from "../member-invitations/index.ts";
import { actorKey, emptyDraft, isInvitationId, isInvitationToken, sameActor } from "./contracts.ts";
import type { AcceptanceAttempt, AcceptanceState, ActorKey } from "./contracts.ts";
import { renderAcceptance } from "./view.ts";
import { clearReference, loadReference, saveReference } from "./recovery.ts";

function initialState(): AcceptanceState {
  const fragment = new URLSearchParams(location.hash.slice(1));
  history.replaceState(null, "", location.pathname);
  document.title = "接受机构邀请 · 声伴";
  const ids = fragment.getAll("invitationId");
  const tokens = fragment.getAll("token");
  const id = ids.length === 1 && isInvitationId(ids[0] ?? "") ? (ids[0] ?? "") : "";
  const token = tokens.length === 1 && isInvitationToken(tokens[0] ?? "") ? (tokens[0] ?? "") : "";
  fragment.delete("token");
  fragment.delete("identityProofRef");
  const invalid = (ids.length > 0 && !id) || (tokens.length > 0 && !token);
  return {
    phase: "loading",
    session: null,
    draft: { invitationId: id, token, proof: "", confirmed: false },
    notice: invalid
      ? { tone: "error", message: "邀请链接的标识或令牌格式有误，请核对原链接，不要猜测标识。" }
      : token && !id
        ? { tone: "info", message: "链接中没有邀请标识，请向邀请人取得原邀请标识并填写。" }
        : null,
    result: null,
    reference: null,
    canRetry: false,
  };
}

class InvitationAcceptancePage {
  private readonly state = initialState();
  private actor: ActorKey | null = null;
  private attempt: AcceptanceAttempt | null = null;
  private controller: AbortController | null = null;
  private generation = 0;

  constructor(private readonly root: HTMLElement) {
    root.addEventListener("input", (event) => this.input(event));
    root.addEventListener("change", (event) => this.input(event));
    root.addEventListener("submit", (event) => {
      event.preventDefault();
      if (event.target instanceof HTMLFormElement && event.target.id === "ia-form")
        void this.submit(false);
    });
    root.addEventListener("click", (event) => this.click(event));
    window.addEventListener("pagehide", () => this.suspend());
    window.addEventListener("hashchange", () => this.fragment());
    window.addEventListener("pageshow", (event) => {
      if (event.persisted) void this.refresh();
    });
    window.addEventListener("focus", () => {
      if (!this.busy() && !document.hidden) void this.refresh();
    });
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) this.suspend();
      else void this.refresh();
    });
    if (document.hidden) {
      this.suspend();
      return;
    }
    this.render();
    void this.refresh();
  }

  private render(focus = false): void {
    renderAcceptance(this.root, this.state, focus);
  }

  private fragment(): void {
    const parameters = new URLSearchParams(location.hash.slice(1));
    const invitation = parameters.has("token") || parameters.has("invitationId");
    const incoming = initialState();
    if (!invitation) return;
    this.suspend();
    if (!document.hidden && !this.state.reference) {
      this.state.draft = incoming.draft;
      this.state.notice = incoming.notice;
    }
    void this.refresh();
  }

  private busy(): boolean {
    return this.state.phase === "submitting" || this.state.phase === "loading";
  }

  private current(generation: number): boolean {
    return generation === this.generation && !document.hidden;
  }

  private clearSensitive(): void {
    this.attempt = null;
    this.state.draft = emptyDraft();
    this.state.result = null;
    this.state.session = null;
    this.state.canRetry = false;
  }

  private suspend(): void {
    this.generation += 1;
    this.controller?.abort();
    this.controller = null;
    if (this.attempt?.sent) {
      this.state.reference = {
        operationId: this.attempt.operationId,
        invitationId: this.attempt.invitationId,
      };
    }
    this.clearSensitive();
    this.state.phase = "loading";
    this.state.notice = {
      tone: "info",
      message: this.state.reference
        ? "已清除核验资料。原提交结果尚未确认；离开页面不会撤回已提交操作。"
        : "为保护邀请资料，页面隐藏或离开后已清除输入。请重新打开原邀请链接。",
    };
    this.render();
  }

  private adopt(session: Awaited<ReturnType<typeof restoreSession>>): boolean {
    const next = actorKey(session.data);
    const changed = this.actor !== null && !sameActor(this.actor, next);
    if (changed) {
      this.clearSensitive();
      this.state.reference = null;
      clearReference();
      this.state.notice = {
        tone: "info",
        message: "当前接受账号已改变，原邀请资料及重试内容已清除。请核对账号并重新打开邀请链接。",
      };
    }
    this.actor = next;
    this.state.session = session;
    return !changed;
  }

  private async refresh(): Promise<void> {
    if (this.state.phase === "submitting" || document.hidden) return;
    this.controller?.abort();
    const controller = new AbortController();
    this.controller = controller;
    const generation = ++this.generation;
    this.state.phase = "loading";
    this.state.session = null;
    this.state.canRetry = false;
    this.render();
    try {
      const session = await restoreSession(
        AbortSignal.any([controller.signal, AbortSignal.timeout(15_000)]),
      );
      if (!this.current(generation) || controller.signal.aborted) return;
      this.adopt(session);
      this.state.reference ??= loadReference(session.data.userId);
      const reference = this.state.reference;
      if (reference) {
        try {
          const receipt = await readInvitationAcceptanceOperation(
            reference.invitationId,
            reference.operationId,
            controller.signal,
          );
          if (!this.current(generation) || controller.signal.aborted) return;
          const current = await restoreSession(controller.signal);
          if (!this.current(generation)) return;
          if (!this.adopt(current)) {
            this.state.phase = "ready";
            return;
          }
          if (receipt.data.acceptedBy !== current.data.userId)
            throw new MemberInvitationError("接受回执与当前账号不一致。", { kind: "contract" });
          this.state.result = receipt.data;
          this.state.reference = null;
          this.state.draft = emptyDraft();
          this.attempt = null;
          clearReference();
          this.state.notice = {
            tone: "success",
            message: "已确认原接受操作，并重新读取当前成员资格。",
          };
        } catch (error: unknown) {
          if (!this.current(generation) || controller.signal.aborted) return;
          if (error instanceof MemberInvitationError && error.status === 401)
            throw new AccountError("会话已失效。", 401);
          this.state.phase = "unknown";
          this.state.canRetry = this.attempt !== null;
          this.state.notice = {
            tone: "error",
            message: "原接受结果尚未确认，保留原标识。可重新查询原操作。",
          };
          this.render();
          return;
        }
      }
      this.state.phase = this.state.result ? "accepted" : this.attempt ? "unknown" : "ready";
      this.state.canRetry = this.attempt !== null;
    } catch (error: unknown) {
      if (!this.current(generation) || controller.signal.aborted) return;
      this.readFailure(error);
    } finally {
      if (this.current(generation)) {
        this.controller = null;
        this.render();
      }
    }
  }

  private readFailure(error: unknown): void {
    this.state.session = null;
    this.state.canRetry = false;
    if (error instanceof AccountError && (error.status === 401 || error.status === 403)) {
      this.clearSensitive();
      this.state.phase = "signedOut";
      this.state.notice = {
        tone: "info",
        message:
          "当前会话不可用。请登录正确账号，返回后重新打开原邀请链接；链接资料不会随登录传递。",
      };
      return;
    }
    this.state.phase = "error";
    this.state.notice = {
      tone: "error",
      message: "暂时无法核对当前账号，请重新读取。未确认当前账号前不会发送或重试接受请求。",
    };
  }

  private input(event: Event): void {
    const input = event.target;
    if (
      !(input instanceof HTMLInputElement) ||
      this.state.phase !== "ready" ||
      this.attempt ||
      this.state.reference
    )
      return;
    if (input.id === "ia-invitation-id") this.state.draft.invitationId = input.value;
    if (input.id === "ia-token") this.state.draft.token = input.value;
    if (input.id === "ia-proof") this.state.draft.proof = input.value;
    if (input.id === "ia-confirm") this.state.draft.confirmed = input.checked;
    this.render();
  }

  private click(event: MouseEvent): void {
    const target = event.target instanceof Element ? event.target.closest("[data-action]") : null;
    if (!(target instanceof HTMLElement)) return;
    const action = target.dataset.action;
    if (action === "account") this.suspend();
    if (action === "refresh" && !this.busy()) void this.refresh();
    if (action === "retry") void this.submit(true);
    if (action === "stop") this.controller?.abort();
    if (action === "cancel" && !this.busy() && !this.attempt) {
      this.state.draft = emptyDraft();
      this.state.notice = { tone: "info", message: "已取消填写并清除邀请资料，未发送接受请求。" };
      this.render(true);
    }
  }

  private newAttempt(): AcceptanceAttempt | null {
    if (this.state.reference) return null;
    const draft = this.state.draft;
    if (
      !this.actor ||
      !isInvitationId(draft.invitationId) ||
      !isInvitationToken(draft.token) ||
      !draft.proof.trim() ||
      [...draft.proof].length > 256 ||
      !draft.confirmed
    ) {
      this.state.notice = {
        tone: "error",
        message: "请填写原邀请标识、令牌及核验引用，并明确确认当前账号。",
      };
      this.render(true);
      return null;
    }
    return {
      actor: this.actor,
      invitationId: draft.invitationId.toLowerCase(),
      operationId: crypto.randomUUID(),
      body: { token: draft.token, identityProofRef: draft.proof },
      sent: false,
      uncertain: false,
    };
  }

  private async submit(retry: boolean): Promise<void> {
    if (this.busy() || !this.state.session || !this.actor || document.hidden) return;
    if (
      retry ? this.state.phase !== "unknown" || !this.state.canRetry : this.state.phase !== "ready"
    )
      return;
    const attempt = retry ? this.attempt : this.attempt ? null : this.newAttempt();
    if (!attempt || !sameActor(attempt.actor, this.actor)) return;
    this.controller?.abort();
    const controller = new AbortController();
    this.controller = controller;
    const generation = ++this.generation;
    this.attempt = attempt;
    this.state.phase = "submitting";
    this.state.canRetry = false;
    this.state.notice = { tone: "info", message: "正在重新核对当前账号并提交，请稍候。" };
    this.render();
    try {
      const session = await restoreSession(
        AbortSignal.any([controller.signal, AbortSignal.timeout(15_000)]),
      );
      if (!this.current(generation)) return;
      if (!this.adopt(session) || !sameActor(attempt.actor, actorKey(session.data))) {
        this.state.phase = "ready";
        return;
      }
      if (controller.signal.aborted) throw new AccountError("已停止核对账号。", 0);
      this.state.reference = {
        operationId: attempt.operationId,
        invitationId: attempt.invitationId,
      };
      saveReference(attempt.actor.userId, this.state.reference);
      attempt.sent = true;
      this.state.notice = {
        tone: "info",
        message: "正在提交接受请求。停止等待只会中断本页连接，不会撤回服务端操作。",
      };
      this.render();
      const reply = await acceptMemberInvitation(
        attempt.invitationId,
        attempt.body,
        attempt.operationId,
        session.meta.csrfToken,
        controller.signal,
      );
      if (!this.current(generation)) return;
      if (reply.data.acceptedBy !== attempt.actor.userId)
        throw new MemberInvitationError("接受回执与原接受账号不一致。", { outcomeUnknown: true });
      const current = await restoreSession(
        AbortSignal.any([controller.signal, AbortSignal.timeout(15_000)]),
      );
      if (!this.current(generation)) return;
      if (!this.adopt(current) || !sameActor(attempt.actor, actorKey(current.data))) {
        this.state.phase = "ready";
        return;
      }
      this.state.result = reply.data;
      this.state.reference = null;
      clearReference();
      this.state.draft = emptyDraft();
      this.attempt = null;
      this.state.phase = "accepted";
      this.state.notice = {
        tone: "success",
        message:
          "已收到服务端接受回执，并重新读取了当前账号。下方分别显示接受事实和最近核对的成员资格。",
      };
    } catch (error: unknown) {
      if (!this.current(generation)) return;
      this.writeFailure(error, attempt, controller.signal.aborted);
    } finally {
      if (this.current(generation)) {
        this.controller = null;
        this.render(true);
      }
    }
  }

  private writeFailure(error: unknown, attempt: AcceptanceAttempt, stopped: boolean): void {
    if (error instanceof AccountError && (error.status === 401 || error.status === 403)) {
      this.readFailure(error);
      return;
    }
    if (error instanceof MemberInvitationError && error.status === 401) {
      this.readFailure(new AccountError("会话失效。", 401));
      return;
    }
    const unknown =
      attempt.sent && (!(error instanceof MemberInvitationError) || error.outcomeUnknown);
    if (unknown || attempt.uncertain) {
      attempt.uncertain = true;
      if (error instanceof AccountError) this.state.session = null;
      this.state.phase = this.state.session ? "unknown" : "error";
      this.state.canRetry = this.attempt !== null && this.state.session !== null;
      const reason =
        error instanceof AccountError
          ? "暂时无法重新核对当前账号。"
          : error instanceof MemberInvitationError && error.kind === "timeout"
            ? "接受请求超时。"
            : error instanceof MemberInvitationError && error.kind === "network"
              ? "网络连接中断。"
              : "未收到完整且一致的接受结果。";
      this.state.notice = {
        tone: "error",
        message:
          !unknown && error instanceof MemberInvitationError
            ? `本次重试被拒绝：${error.message}原提交结果仍未确认，已保留原标识和相同内容；请向邀请人核对。`
            : stopped
              ? "已停止等待，接受结果尚未确认。停止等待不会撤回服务端操作；可使用原标识和相同内容重试。"
              : `${reason}已在本页内存保留原标识和相同内容，请核对当前账号后原样重试。`,
      };
      return;
    }
    this.attempt = null;
    this.state.reference = null;
    clearReference();
    this.state.phase = "ready";
    this.state.canRetry = false;
    this.state.draft.confirmed = false;
    if (error instanceof AccountError && !stopped) {
      this.readFailure(error);
      return;
    }
    this.state.notice = {
      tone: error instanceof MemberInvitationError ? "error" : "info",
      message:
        error instanceof MemberInvitationError
          ? error.message
          : stopped
            ? "已停止核对账号，尚未发送接受请求。请重新核对后确认。"
            : "账号核对未完成，尚未发送接受请求。请重新读取账号后再确认。",
    };
  }
}

const root = document.getElementById("invitation-acceptance-app");
if (root instanceof HTMLElement) new InvitationAcceptancePage(root);
