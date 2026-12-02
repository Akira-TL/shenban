import { AccountError, restoreSession } from "../../account/api.ts";
import type { IdentityResponse } from "../../account/contracts.ts";
import { isTimestamp } from "../../grants/api/primitives.ts";
import { normalizedText } from "../../member-invitations/primitives.ts";
import { PlanError } from "../api.ts";
import type { Plan, Scope } from "../contracts.ts";
import { allowedRole, control, sameSession, statusText } from "../navigation.ts";
import { readWithdrawal, submitWithdrawal, validWithdrawalReason } from "./api.ts";
import type { WithdrawalOperation, WithdrawalReceipt } from "./api.ts";

export interface WithdrawalView {
  readonly scope: Scope;
  readonly plan: Plan;
  readonly nickname: string;
  readonly timezone: string;
  readonly session: IdentityResponse;
  readonly signal: AbortSignal;
  readonly writable: boolean;
}

type Attempt = { readonly previousId: string | null } & (
  | { readonly kind: "pending"; readonly operation: WithdrawalOperation }
  | { readonly kind: "accepted"; readonly withdrawalId: string }
);

interface Selection {
  readonly controller: AbortController;
  readonly signal: AbortSignal;
  phase: "idle" | "sending" | "reading";
  receipt: WithdrawalReceipt | null;
  needsPlan: boolean;
  error: string;
  reason: string;
}

function utcTime(value: string): string {
  if (!isTimestamp(value)) throw new PlanError("暂时无法核对服务端时间，请重新确认。");
  const fraction = /^\.\d+/.exec(value.slice(19))?.[0] ?? "";
  return `${new Date(value).toISOString().slice(0, 19)}${fraction}Z`;
}

function localTime(value: string, timezone: string): string {
  try {
    return new Intl.DateTimeFormat("zh-CN", {
      timeZone: timezone,
      dateStyle: "medium",
      timeStyle: "medium",
      hourCycle: "h23",
    }).format(new Date(value));
  } catch {
    return value;
  }
}

function receiptMessage(receipt: WithdrawalReceipt): string {
  if (receipt.status === "queued") return "撤回中，正在等待执行回执。";
  if (receipt.status === "failed") {
    return receipt.failureCode === "AUTHORITY_CHANGED"
      ? "撤回失败，执行时的操作权限已变化。"
      : "撤回失败。";
  }
  return receipt.withdrawnCount === null
    ? "已撤回。"
    : `已撤回，取消了 ${receipt.withdrawnCount} 项尚未开始的任务。`;
}

function matchesProjection(plan: Plan, receipt: WithdrawalReceipt): boolean {
  if (plan.withdrawalId !== receipt.withdrawalId) return false;
  if (receipt.status === "queued") return plan.status === "withdrawing";
  if (receipt.status === "succeeded") return plan.status === "withdrawn";
  return plan.status !== "withdrawing" && plan.status !== "withdrawn";
}

export class WithdrawalPanel {
  private readonly open = control("plan-withdraw", HTMLButtonElement);
  private readonly dialog = control("plan-withdraw-dialog", HTMLDialogElement);
  private readonly subject = control("plan-withdraw-subject", HTMLElement);
  private readonly input = control("plan-withdraw-reason", HTMLTextAreaElement);
  private readonly validation = control("plan-withdraw-validation", HTMLElement);
  private readonly status = control("plan-withdraw-status", HTMLElement);
  private readonly message = control("plan-withdraw-message", HTMLElement);
  private readonly details = control("plan-withdraw-details", HTMLElement);
  private readonly error = control("plan-withdraw-error", HTMLElement);
  private readonly retry = control("plan-withdraw-repeat", HTMLButtonElement);
  private readonly refresh = control("plan-withdraw-refresh", HTMLButtonElement);
  private readonly attempts = new Map<string, Attempt>();
  private ownerSessionId: string | null = null;
  private selection: Selection | null = null;
  private poll: ReturnType<typeof setTimeout> | undefined;

  constructor(
    private readonly context: () => WithdrawalView | null,
    private readonly reloadPlan: (view: WithdrawalView, signal: AbortSignal) => Promise<void>,
    private readonly inaccessible: (error: unknown) => void,
  ) {
    this.open.addEventListener("click", () => this.confirmation());
    control("plan-withdraw-form", HTMLFormElement).addEventListener("submit", (event) => {
      event.preventDefault();
      this.confirm();
    });
    control("plan-withdraw-cancel", HTMLButtonElement).addEventListener("click", () =>
      this.dialog.close(),
    );
    this.dialog.addEventListener("close", () => {
      if (!this.dialog.open) this.input.value = "";
    });
    this.input.addEventListener("input", () => this.validate(""));
    this.retry.addEventListener("click", () => void this.send());
    this.refresh.addEventListener("click", () => void this.check());
  }

  clear(): void {
    this.selection?.controller.abort();
    this.selection = null;
    clearTimeout(this.poll);
    if (this.dialog.open) this.dialog.close();
    this.open.hidden = this.status.hidden = true;
    this.subject.textContent = this.message.textContent = this.details.textContent = "";
    this.input.value = this.error.textContent = "";
    this.validate("");
  }

  forget(): void {
    this.attempts.clear();
    this.ownerSessionId = null;
  }

  selected(): void {
    this.clear();
    const view = this.context();
    if (!view) return;
    if (this.ownerSessionId !== view.session.meta.sessionId) this.forget();
    this.ownerSessionId = view.session.meta.sessionId;
    const controller = new AbortController();
    const selection: Selection = {
      controller,
      signal: AbortSignal.any([controller.signal, view.signal]),
      phase: "idle",
      receipt: null,
      needsPlan: false,
      error: "",
      reason: "",
    };
    this.selection = selection;
    this.draw(selection, view);
    if (this.withdrawalId(view)) void this.check();
  }

  private current(selection: Selection): boolean {
    return this.selection === selection && !selection.signal.aborted;
  }

  private attempt(view: WithdrawalView): Attempt | undefined {
    const key = view.plan.planVersionId;
    const attempt = this.attempts.get(key);
    if (attempt && view.plan.withdrawalId && view.plan.withdrawalId !== attempt.previousId) {
      this.attempts.delete(key);
      return undefined;
    }
    return attempt;
  }

  private withdrawalId(view: WithdrawalView): string | null {
    const attempt = this.attempt(view);
    if (attempt?.kind === "pending") return null;
    return attempt?.withdrawalId ?? view.plan.withdrawalId;
  }

  private canConfirm(selection: Selection, view: WithdrawalView): boolean {
    const { plan, writable } = view;
    if (!writable || selection.needsPlan || this.attempt(view)?.kind === "pending") return false;
    if (plan.status !== "active" && plan.status !== "published") return false;
    const id = this.withdrawalId(view);
    return !id || (selection.receipt?.withdrawalId === id && selection.receipt.status === "failed");
  }

  private draw(selection: Selection, view: WithdrawalView): void {
    const attempt = this.attempt(view);
    const id = this.withdrawalId(view);
    const receipt = selection.receipt?.withdrawalId === id ? selection.receipt : null;
    const pending = attempt?.kind === "pending" ? attempt.operation.body : null;
    const busy = selection.phase !== "idle";
    const sending = selection.phase === "sending";
    const hasWithdrawal = view.plan.status === "withdrawing" || view.plan.status === "withdrawn";
    this.open.hidden = !this.canConfirm(selection, view);
    this.open.disabled = busy;
    this.open.textContent =
      receipt?.status === "failed" || selection.error ? "重新确认撤回" : "撤回计划";
    this.retry.hidden = !pending;
    this.retry.disabled = busy || !view.writable;
    this.refresh.hidden = !!pending || (!id && !hasWithdrawal && !selection.needsPlan);
    this.refresh.disabled = busy;
    let summary = "";
    if (sending) summary = "正在核对会话并提交撤回…";
    else if (pending) summary = "撤回提交结果待核对。";
    else if (receipt) summary = receiptMessage(receipt);
    else if (view.plan.status === "withdrawing" || attempt?.kind === "accepted") {
      summary = "撤回中，正在等待执行回执。";
    } else if (id || hasWithdrawal || selection.phase === "reading") {
      summary = selection.error ? "撤回回执待核对。" : "正在核对撤回回执…";
    }
    this.status.hidden = !summary && !selection.error && this.refresh.hidden;
    if (this.message.textContent !== summary) this.message.textContent = summary;
    this.message.hidden = !summary;
    const result = sending ? null : (receipt ?? pending);
    this.details.hidden = !result;
    this.details.textContent = result
      ? `申请生效时间 ${localTime(result.effectiveAt, view.timezone)}\n撤回原因 ${result.reason}`
      : "";
    this.error.hidden = !selection.error;
    this.error.textContent = selection.error;
  }

  private validate(message: string): void {
    this.validation.textContent = message;
    if (message) this.input.setAttribute("aria-invalid", "true");
    else this.input.removeAttribute("aria-invalid");
  }

  private confirmation(): void {
    const selection = this.selection;
    const view = this.context();
    if (!selection || !view || this.open.disabled || !this.canConfirm(selection, view)) return;
    this.subject.textContent = `${view.nickname} · 第 ${view.plan.version} 版`;
    this.input.value = selection.reason;
    this.validate("");
    this.dialog.showModal();
  }

  private confirm(): void {
    if (!this.dialog.open) return;
    const reason = normalizedText(this.input.value);
    if (!validWithdrawalReason(reason)) {
      this.validate("请填写 1 至 500 个字符的撤回原因。");
      this.input.focus();
      return;
    }
    this.dialog.close();
    void this.send(reason);
  }

  private async send(reason?: string): Promise<void> {
    const selection = this.selection;
    const view = this.context();
    if (!selection || !view || !view.writable || selection.phase !== "idle") return;
    const previous = this.attempt(view);
    const pending = previous?.kind === "pending" ? previous : null;
    if (!pending && (reason === undefined || !this.canConfirm(selection, view))) return;
    const originalReason = pending?.operation.body.reason ?? reason ?? "";
    selection.reason = originalReason;
    selection.phase = "sending";
    selection.error = "";
    this.draw(selection, view);
    const versionId = view.plan.planVersionId;
    const { signal } = selection;
    let check = false;
    try {
      const session = await restoreSession(AbortSignal.any([signal, AbortSignal.timeout(15000)]));
      if (!this.current(selection)) return;
      if (
        !sameSession(view.session, session) ||
        !allowedRole("guardian", session) ||
        Date.parse(session.meta.sessionExpiresAt) <= Date.parse(session.meta.serverTime)
      ) {
        throw new AccountError("监护会话已变化，请重新核对。", 401);
      }
      const operation = pending?.operation ?? {
        operationId: crypto.randomUUID(),
        body: {
          effectiveAt: utcTime(session.meta.serverTime),
          reason: originalReason,
          expectedRevision: view.plan.revision,
        },
      };
      const previousId = pending ? pending.previousId : view.plan.withdrawalId;
      this.attempts.set(versionId, { kind: "pending", operation, previousId });
      const withdrawalId = await submitWithdrawal(
        view.scope,
        versionId,
        operation,
        session.meta.csrfToken,
        signal,
      );
      if (!this.current(selection)) return;
      this.attempts.set(versionId, { kind: "accepted", withdrawalId, previousId });
      selection.receipt = null;
      selection.reason = "";
      check = true;
    } catch (error) {
      if (!this.current(selection)) return;
      if ((error instanceof AccountError || error instanceof PlanError) && error.status === 401) {
        this.inaccessible(error);
      } else if (
        error instanceof PlanError &&
        error.code &&
        error.status >= 400 &&
        error.status < 500 &&
        error.status !== 408 &&
        error.status !== 429
      ) {
        this.attempts.delete(versionId);
        selection.error = error.message;
        const latest = await this.readProjection(selection, view);
        const id = latest && this.withdrawalId(latest);
        check = !!id && id !== selection.receipt?.withdrawalId;
      } else {
        selection.error = statusText(error);
        if (this.attempt(view)?.kind === "pending") {
          selection.phase = "reading";
          this.draw(selection, view);
          const latest = await this.readProjection(selection, view);
          check = latest !== null && this.withdrawalId(latest) !== null;
        }
      }
    } finally {
      const latest = this.context();
      if (this.current(selection) && latest) {
        selection.phase = "idle";
        this.draw(selection, latest);
      }
    }
    if (check && this.current(selection)) void this.check();
  }

  private async readProjection(
    selection: Selection,
    view: WithdrawalView,
  ): Promise<WithdrawalView | null> {
    selection.needsPlan = true;
    try {
      await this.reloadPlan(view, selection.signal);
      if (!this.current(selection)) return null;
      selection.needsPlan = false;
      return this.context();
    } catch (error) {
      if (!this.current(selection)) return null;
      if (error instanceof PlanError && [401, 403, 404, 410].includes(error.status)) {
        this.inaccessible(error);
      } else {
        const message = "暂时无法核对最新版本。";
        selection.error = selection.error ? `${selection.error} ${message}` : message;
      }
      return null;
    }
  }

  private async check(): Promise<void> {
    const selection = this.selection;
    let view = this.context();
    if (!selection || !view || selection.phase !== "idle") return;
    if (this.attempt(view)?.kind === "pending") return;
    clearTimeout(this.poll);
    selection.phase = "reading";
    selection.error = "";
    this.draw(selection, view);
    let next = false;
    try {
      if (!this.withdrawalId(view)) view = await this.readProjection(selection, view);
      if (!view || !this.current(selection)) return;
      const id = this.withdrawalId(view);
      if (!id) {
        if (view.plan.status === "withdrawing" || view.plan.status === "withdrawn") {
          selection.error = "暂未取得撤回回执，请刷新撤回状态。";
        }
        return;
      }
      const receipt = await readWithdrawal(
        view.scope,
        view.plan.planVersionId,
        id,
        selection.signal,
      );
      if (!this.current(selection)) return;
      selection.receipt = receipt;
      next = receipt.status === "queued";
      if (selection.needsPlan || !matchesProjection(view.plan, receipt)) {
        this.draw(selection, view);
        const latest = await this.readProjection(selection, view);
        next ||= !!latest && this.withdrawalId(latest) !== id;
      }
    } catch (error) {
      if (!this.current(selection)) return;
      if (error instanceof PlanError && error.status === 401) this.inaccessible(error);
      else {
        if (error instanceof PlanError && [403, 404, 410].includes(error.status)) {
          selection.receipt = null;
        }
        selection.error = statusText(error);
      }
    } finally {
      const latest = this.context();
      if (this.current(selection) && latest) {
        selection.phase = "idle";
        this.draw(selection, latest);
        if (next) this.poll = setTimeout(() => void this.check(), 1500);
      }
    }
  }
}
