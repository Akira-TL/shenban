import { AccountError, restoreSession } from "../account/api.ts";
import { MemberInvitationError } from "../member-invitations/http.ts";
import { acceptanceRejection, acceptInvitation, readAcceptanceOperation } from "./client.ts";
import { actorKey, emptyDraft, isInvitationId, isInvitationToken, sameActor } from "./contracts.ts";
import type { AcceptanceAttempt, AcceptanceDraft, AcceptanceState, ActorKey } from "./contracts.ts";
import type { AcceptanceReceipt } from "./receipt.ts";
import { clearReference, loadReference, saveReference } from "./recovery.ts";

function initialState(): AcceptanceState {
  const fragment = new URLSearchParams(location.hash.slice(1));
  history.replaceState(null, "", location.pathname);
  const ids = fragment.getAll("invitationId");
  const tokens = fragment.getAll("token");
  const id = ids.length === 1 && isInvitationId(ids[0] ?? "") ? (ids[0] ?? "") : "";
  const token = tokens.length === 1 && isInvitationToken(tokens[0] ?? "") ? (tokens[0] ?? "") : "";
  const invalid = (ids.length > 0 && !id) || (tokens.length > 0 && !token);
  return {
    phase: "loading",
    session: null,
    draft: invalid ? emptyDraft() : { invitationId: id, token, proof: "", confirmed: false },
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

export class InvitationAcceptancePage {
  private readonly state = initialState();
  private invitationId = this.state.draft.invitationId || (this.state.notice ? "" : undefined);
  private actor: ActorKey | null = null;
  private attempt: AcceptanceAttempt | null = null;
  private controller: AbortController | null = null;
  private generation = 0;

  constructor(private readonly display: (state: AcceptanceState, focus?: boolean) => void) {}

  private render(focus = false): void {
    this.display(this.state, focus);
  }

  fragment(): void {
    const parameters = new URLSearchParams(location.hash.slice(1));
    const invitation = parameters.has("token") || parameters.has("invitationId");
    const incoming = initialState();
    if (!invitation) return;
    this.suspend();
    if (!document.hidden) {
      this.state.reference = null;
      this.invitationId = incoming.draft.invitationId || "";
      this.state.draft = incoming.draft;
      this.state.notice = incoming.notice;
    }
    void this.refresh();
  }

  busy(): boolean {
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

  suspend(): void {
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
        ? "核验资料已清除。返回后可以查询原接受记录。"
        : "为保护邀请资料，页面隐藏或离开后已清除输入。请重新打开原邀请链接。",
    };
    this.render();
  }

  private adopt(session: Awaited<ReturnType<typeof restoreSession>>): boolean {
    const next = actorKey(session.data);
    const changed = this.actor !== null && !sameActor(this.actor, next);
    if (changed) {
      if (this.actor?.userId === next.userId) clearReference(next.userId);
      this.clearSensitive();
      this.state.reference = null;
      this.invitationId = undefined;
      this.state.phase = "ready";
      this.state.notice = {
        tone: "info",
        message: "当前接受账号已改变，原邀请资料及重试内容已清除。请核对账号并重新打开邀请链接。",
      };
    }
    this.actor = next;
    if (session.data.roles.includes("child")) {
      this.clearSensitive();
      this.state.reference = null;
      this.state.phase = "restricted";
      this.state.notice = {
        tone: "info",
        message: "儿童账号不能接受邀请。请让受邀的成年人使用自己的账号打开原链接。",
      };
      return false;
    }
    this.state.session = session;
    return !changed;
  }

  async refresh(): Promise<void> {
    if (this.state.phase === "submitting" || document.hidden) return;
    this.controller?.abort();
    const controller = new AbortController();
    this.controller = controller;
    const generation = ++this.generation;
    if (["error", "signedOut", "restricted"].includes(this.state.phase)) this.state.notice = null;
    this.state.phase = "loading";
    this.state.session = null;
    this.state.canRetry = false;
    this.render();
    try {
      const session = await restoreSession(
        AbortSignal.any([controller.signal, AbortSignal.timeout(15_000)]),
      );
      if (!this.current(generation) || controller.signal.aborted) return;
      if (!this.adopt(session)) return;
      if (!this.state.draft.token || this.invitationId)
        this.state.reference ??= loadReference(session.data.userId, this.invitationId);
      const reference = this.state.reference;
      if (reference) {
        this.invitationId = reference.invitationId;
        if (!this.attempt) this.state.draft = emptyDraft();
        try {
          const receipt = await readAcceptanceOperation(
            { ...reference, userId: session.data.userId },
            controller.signal,
          );
          if (!this.current(generation) || controller.signal.aborted) return;
          await this.finishReceipt(receipt.data, generation, controller.signal);
          return;
        } catch (error: unknown) {
          if (!this.current(generation) || controller.signal.aborted) return;
          if (error instanceof MemberInvitationError && error.status === 401)
            throw new AccountError("会话已失效。", 401);
          const denied = error instanceof MemberInvitationError && error.status === 403;
          if (denied) {
            this.attempt = null;
            this.state.draft = emptyDraft();
          }
          this.state.phase = "unknown";
          this.state.canRetry = this.attempt !== null;
          this.state.notice = {
            tone: "error",
            message: denied
              ? "当前账号无权查询这次接受记录，请核对账号。"
              : "尚未查到可以确认的原接受记录。请稍后用原操作标识再查一次。",
          };
          return;
        }
      }
      this.state.phase = this.state.result ? "accepted" : this.attempt ? "retryable" : "ready";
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

  private async finishReceipt(
    receipt: AcceptanceReceipt,
    generation: number,
    signal: AbortSignal,
  ): Promise<void> {
    this.attempt = null;
    this.state.draft = emptyDraft();
    this.state.canRetry = false;
    this.state.session = null;
    this.state.result = null;
    this.state.phase = "loading";
    this.state.notice = { tone: "info", message: "已收到接受记录，正在核对账号现在的权限。" };
    this.render();
    try {
      const session = await restoreSession(AbortSignal.any([signal, AbortSignal.timeout(15_000)]));
      if (!this.current(generation)) return;
      if (!this.adopt(session)) return;
      this.state.result = receipt;
      this.state.reference = null;
      clearReference(session.data.userId, receipt);
      this.state.phase = "accepted";
      this.state.notice = null;
    } catch (error: unknown) {
      if (!this.current(generation)) return;
      this.readFailure(error, "已收到接受记录，当前权限暂时无法核对。请重新读取账号和原操作。");
    }
  }

  private readFailure(error: unknown, message = "暂时无法核对当前账号，请重新读取账号。"): void {
    this.state.session = null;
    this.state.canRetry = false;
    if (error instanceof AccountError && (error.status === 401 || error.status === 403)) {
      this.clearSensitive();
      this.state.phase = "signedOut";
      this.state.notice = {
        tone: "info",
        message: "当前会话不可用。请登录受邀账号，再重新打开原邀请链接。",
      };
      return;
    }
    this.state.phase = "error";
    this.state.notice = {
      tone: "error",
      message,
    };
  }

  edit(change: Partial<AcceptanceDraft>): void {
    if (this.state.phase !== "ready" || this.attempt || this.state.reference) return;
    this.state.draft = { ...this.state.draft, confirmed: false, ...change };
    this.render();
  }

  stop(): void {
    this.controller?.abort();
  }

  cancel(): void {
    if (
      (this.state.phase === "ready" || this.state.phase === "retryable") &&
      !this.state.reference
    ) {
      this.attempt = null;
      this.state.phase = "ready";
      this.state.canRetry = false;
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
        message: "请填写原邀请标识、令牌和核验编号，再确认接受账号。",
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

  async submit(retry = false): Promise<void> {
    if (this.busy() || !this.state.session || !this.actor || document.hidden) return;
    if (retry ? !this.state.canRetry : this.state.phase !== "ready") return;
    const attempt = retry ? this.attempt : this.attempt ? null : this.newAttempt();
    if (!attempt || !sameActor(attempt.actor, this.actor)) return;
    this.invitationId = attempt.invitationId;
    if (!retry && loadReference(attempt.actor.userId, attempt.invitationId)) {
      await this.refresh();
      return;
    }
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
      if (!this.adopt(session) || !sameActor(attempt.actor, actorKey(session.data))) return;
      if (controller.signal.aborted) throw new AccountError("已停止核对账号。", 0);
      this.state.reference = {
        operationId: attempt.operationId,
        invitationId: attempt.invitationId,
      };
      try {
        saveReference(attempt.actor.userId, this.state.reference);
      } catch {
        throw new MemberInvitationError("无法保存本次操作标识，请检查标签页的存储设置后再确认。", {
          kind: "input",
        });
      }
      attempt.sent = true;
      this.state.notice = {
        tone: "info",
        message: "正在提交接受请求。停止等待只会中断本页连接，不会撤回服务端操作。",
      };
      this.render();
      const reply = await acceptInvitation(
        { ...this.state.reference, userId: attempt.actor.userId },
        attempt.body,
        session.meta.csrfToken,
        controller.signal,
      );
      if (!this.current(generation)) return;
      await this.finishReceipt(reply.data, generation, controller.signal);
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
    if (
      !unknown &&
      !attempt.uncertain &&
      error instanceof MemberInvitationError &&
      error.status === 429
    ) {
      clearReference(attempt.actor.userId, attempt);
      attempt.sent = false;
      this.state.reference = null;
      this.state.phase = "retryable";
      this.state.canRetry = true;
      this.state.notice = {
        tone: "info",
        message: "请求过于频繁，本次未接受。请稍后用原标识和相同内容重试。",
      };
      return;
    }
    if (
      error instanceof MemberInvitationError &&
      !unknown &&
      [403, 404, 410].includes(error.status)
    ) {
      this.attempt = null;
      this.state.draft = emptyDraft();
    }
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
            ? `${acceptanceRejection(error)}原提交结果仍待确认，请查询原操作。`
            : stopped
              ? "已停止等待，接受结果尚未确认。可以查询原操作，也可以用原标识和相同内容重试。"
              : `${reason}已在本页内存保留原标识和相同内容，请核对当前账号后原样重试。`,
      };
      return;
    }
    this.attempt = null;
    this.state.reference = null;
    clearReference(attempt.actor.userId, attempt);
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
          ? acceptanceRejection(error)
          : stopped
            ? "已停止核对账号，尚未发送接受请求。请重新核对后确认。"
            : "账号核对未完成，尚未发送接受请求。请重新读取账号后再确认。",
    };
  }
}
