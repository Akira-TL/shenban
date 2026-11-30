import { AccountError, restoreSession } from "../account/api.ts";
import type { IdentityResponse } from "../account/contracts.ts";
import { readConsentPolicy } from "./api.ts";
import type { Consent, ConsentPolicyDialogOptions, ConsentPolicySnapshot } from "./contracts.ts";
import { isConsent, isIdentifier } from "./guards.ts";
import { ConsentError } from "./http.ts";
import { createConsentPolicyView, renderConsentPolicy } from "./policy-view.ts";
import "./styles.css";

class ConsentPolicyDialog {
  private readonly view = createConsentPolicyView();
  private readonly lifetime = new AbortController();
  private readonly returnFocus = document.activeElement;
  private observer: MutationObserver | null = null;
  private reading: AbortController | null = null;
  private expiryTimer: number | undefined;
  private generation = 0;
  private finished = false;

  constructor(
    private readonly consent: Consent,
    private readonly options: ConsentPolicyDialogOptions,
    private readonly settle: (failure?: ConsentError) => void,
  ) {}

  open(): void {
    const { dialog, close, back, retry } = this.view;
    const events = { signal: this.lifetime.signal };
    close.addEventListener("click", () => this.finish(), events);
    back.addEventListener("click", () => this.finish(), events);
    retry.addEventListener("click", () => void this.load(), events);
    dialog.addEventListener(
      "cancel",
      (event) => {
        event.preventDefault();
        this.finish();
      },
      events,
    );
    dialog.addEventListener("close", () => this.finish(), events);
    for (const name of ["pagehide", "beforeunload", "popstate", "hashchange"] as const) {
      window.addEventListener(name, () => this.finish(), events);
    }
    document.addEventListener(
      "visibilitychange",
      () => {
        if (document.hidden) this.finish();
      },
      events,
    );
    this.options.signal?.addEventListener("abort", () => this.finish(), { ...events, once: true });
    if (this.options.signal?.aborted || document.hidden) {
      this.finish();
      return;
    }
    if (!document.body || typeof dialog.showModal !== "function") {
      this.finish(
        new ConsentError("当前浏览器无法显示文档弹窗，请使用支持对话框的浏览器。", {
          kind: "input",
        }),
      );
      return;
    }
    document.body.append(dialog);
    try {
      dialog.showModal();
    } catch {
      this.finish(new ConsentError("文档弹窗暂时无法打开，请重新打开。", { kind: "input" }));
      return;
    }
    this.observer = new MutationObserver(() => {
      const style = window.getComputedStyle(dialog);
      if (
        !dialog.isConnected ||
        !dialog.open ||
        dialog.hidden ||
        style.display === "none" ||
        style.visibility === "hidden" ||
        (this.returnFocus instanceof HTMLElement && !this.returnFocus.isConnected)
      )
        this.finish();
    });
    this.observer.observe(document.documentElement, {
      childList: true,
      subtree: true,
      attributes: true,
      attributeFilter: ["open", "hidden", "style", "class"],
    });
    close.focus({ preventScroll: true });
    void this.load();
  }

  finish(failure?: ConsentError): void {
    if (this.finished) return;
    this.finished = true;
    this.generation += 1;
    this.reading?.abort();
    this.reading = null;
    this.lifetime.abort();
    window.clearTimeout(this.expiryTimer);
    this.observer?.disconnect();
    this.observer = null;
    this.view.content.replaceChildren();
    this.view.status.textContent = "";
    this.view.error.textContent = "";
    if (this.view.dialog.open) this.view.dialog.close();
    this.view.dialog.replaceChildren();
    this.view.dialog.remove();
    if (
      !document.hidden &&
      this.returnFocus instanceof HTMLElement &&
      this.returnFocus.isConnected
    ) {
      this.returnFocus.focus({ preventScroll: true });
    }
    this.settle(failure);
  }

  private current(generation: number): boolean {
    return !this.finished && this.generation === generation && !document.hidden;
  }

  private validateSession(session: IdentityResponse, startedAt: number): void {
    if (
      session.data.userId !== this.options.expectedUserId ||
      session.data.userId !== this.consent.guardianId ||
      session.data.status !== "active" ||
      !session.data.roles.includes("guardian")
    ) {
      throw new ConsentError("当前账号与这份同意的监护人不一致，请返回并核对登录账号。", {
        status: 403,
      });
    }
    const remaining =
      Date.parse(session.meta.sessionExpiresAt) -
      Date.parse(session.meta.serverTime) -
      (performance.now() - startedAt);
    if (remaining <= 0)
      throw new ConsentError("会话已失效，请由监护人重新登录后打开文档。", { status: 401 });
    window.clearTimeout(this.expiryTimer);
    this.expiryTimer = window.setTimeout(() => this.finish(), Math.min(remaining, 2_147_483_647));
  }

  private validatePolicy(policy: ConsentPolicySnapshot): void {
    if (
      policy.consentId !== this.consent.consentId ||
      policy.childId !== this.consent.childId ||
      policy.purpose !== this.consent.purpose ||
      policy.policyVersion !== this.consent.policyVersion ||
      policy.dataOrigin !== this.consent.dataOrigin
    ) {
      throw new ConsentError(
        "历史文档与所选同意的儿童、用途、来源或版本不一致，请返回并重新读取。",
        { kind: "contract" },
      );
    }
    if (!policy.available || policy.documents.length === 0) {
      throw new ConsentError("这份同意的完整历史文档暂时无法读取，请稍后重试。", {
        kind: "contract",
      });
    }
  }

  private async load(): Promise<void> {
    if (this.finished) return;
    const generation = ++this.generation;
    this.reading?.abort();
    const reading = new AbortController();
    this.reading = reading;
    const signal = AbortSignal.any([
      reading.signal,
      this.lifetime.signal,
      AbortSignal.timeout(45_000),
    ]);
    const { content, status, error, retry } = this.view;
    content.replaceChildren();
    error.textContent = "";
    error.hidden = true;
    retry.hidden = true;
    retry.disabled = true;
    content.setAttribute("aria-busy", "true");
    status.textContent = "正在核对当前监护账号并读取历史文档…";
    try {
      const startedAt = performance.now();
      const session = await restoreSession(signal);
      if (!this.current(generation)) return;
      this.validateSession(session, startedAt);
      const reply = await readConsentPolicy(this.consent.consentId, signal);
      if (!this.current(generation)) return;
      this.validatePolicy(reply.data);
      const checkedAt = performance.now();
      const confirmed = await restoreSession(signal);
      if (!this.current(generation)) return;
      this.validateSession(confirmed, checkedAt);
      if (confirmed.meta.sessionId !== session.meta.sessionId) {
        throw new ConsentError("读取期间登录会话已有变化，请重新读取文档。", { status: 401 });
      }
      renderConsentPolicy(this.view, reply.data);
    } catch (failure: unknown) {
      if (!this.current(generation)) return;
      content.replaceChildren();
      status.textContent = "";
      const message =
        failure instanceof ConsentError || failure instanceof AccountError
          ? failure.message
          : "历史文档读取失败，请检查网络后重试。";
      const requestId =
        failure instanceof ConsentError || failure instanceof AccountError
          ? failure.requestId
          : null;
      error.textContent = message + (requestId ? ` 请求标识：${requestId}` : "");
      error.hidden = false;
      retry.hidden = false;
      retry.disabled = false;
      error.focus({ preventScroll: false });
    } finally {
      if (this.current(generation)) {
        content.setAttribute("aria-busy", "false");
        this.reading = null;
      }
    }
  }
}

let activeDialog: ConsentPolicyDialog | null = null;

export async function openConsentPolicyDialog(
  consent: Consent,
  options: ConsentPolicyDialogOptions,
): Promise<void> {
  if (!isConsent(consent) || !isIdentifier(options.expectedUserId)) {
    throw new ConsentError("请提供完整的同意记录和期望登录账号。", { kind: "input" });
  }
  activeDialog?.finish();
  if (options.signal?.aborted || document.hidden) return;
  return new Promise((resolve, reject) => {
    const dialog = new ConsentPolicyDialog(
      Object.freeze({ ...consent }),
      { ...options },
      (failure) => {
        if (activeDialog === dialog) activeDialog = null;
        if (failure) reject(failure);
        else resolve();
      },
    );
    activeDialog = dialog;
    dialog.open();
  });
}
