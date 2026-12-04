import { ConsentError } from "../../../consents/api.ts";
import type { Consent, ConsentPurpose, CreateConsentBody } from "../../../consents/contracts.ts";
import { isConsentPurpose } from "../../../consents/guards.ts";
import type { FamilyScope } from "../../flow/state.ts";
import { failureStatus } from "../../flow/state.ts";
import type {
  ConsentBinding,
  ConsentField,
  ConsentForm,
  ConsentHost,
  ConsentPending,
} from "./contracts.ts";
import { busy, clearPrivate, createBody, revokeReason } from "./forms.ts";
import { ConsentPendingStore, isPendingServiceWithdrawal } from "./pending.ts";
import { recover } from "./recovery.ts";
import { sendConsent } from "./operations.ts";
import { context, contract, currentConsent, readablePolicy, revokeInputs } from "./requests.ts";

interface Ticket {
  readonly form: ConsentForm;
  readonly controller: AbortController;
  readonly generation: number;
}

type TrackServiceWithdrawal = (
  scope: FamilyScope,
  consentId: string,
  jobId?: string,
) => (() => void) | undefined;

export class ConsentFlow {
  private readonly host: ConsentHost;
  private readonly changed: () => void;
  private readonly store: ConsentPendingStore;
  private readonly visible: () => boolean;
  private readonly refreshed: (scope: FamilyScope) => void;
  private readonly trackServiceWithdrawal: TrackServiceWithdrawal;
  private value: ConsentForm | null = null;
  private request: AbortController | null = null;
  private generation = 0;
  storageProblem: string | null = null;

  constructor(
    host: ConsentHost,
    changed: () => void,
    store = new ConsentPendingStore(),
    visible: () => boolean = () => true,
    refreshed: (scope: FamilyScope) => void = () => {},
    trackServiceWithdrawal: TrackServiceWithdrawal = () => undefined,
  ) {
    this.host = host;
    this.changed = changed;
    this.store = store;
    this.visible = visible;
    this.refreshed = refreshed;
    this.trackServiceWithdrawal = trackServiceWithdrawal;
  }

  get state(): ConsentForm | null {
    if (this.value && !this.host.matches(this.value.scope)) this.close();
    return this.value;
  }
  get dirty(): boolean {
    const form = this.value;
    return Boolean(form && (form.code || form.reason || form.expiresDate || form.confirmed));
  }
  get pendingItems(): readonly ConsentPending[] {
    const scope = this.host.scope();
    if (!scope) return [];
    try {
      const items = this.store.list(scope);
      this.storageProblem = null;
      return items;
    } catch {
      this.storageProblem = "本机核对标识无法读取；本次不会发送新的同意修改。";
      return [];
    }
  }
  get pending(): ConsentPending | null {
    const items = this.pendingItems;
    return (
      (this.value ? items.find((item) => item.purpose === this.value?.purpose) : items[0]) ?? null
    );
  }

  close(): void {
    this.generation++;
    this.request?.abort();
    this.request = null;
    if (this.value) clearPrivate(this.value);
    this.value = null;
    this.changed();
  }

  private start(
    action: ConsentForm["action"],
    purpose: ConsentPurpose,
    consent: Consent | null,
  ): boolean {
    const scope = this.host.scope();
    const child = this.host.state.selectedChild;
    if (!scope || !child || child.childId !== scope.childId || !isConsentPurpose(purpose))
      return false;
    this.close();
    this.value = {
      scope,
      child,
      timezone: this.host.timezone,
      action,
      purpose,
      consent,
      phase: "loading",
      context: null,
      snapshot: null,
      code: "",
      reason: "",
      expiresDate: "",
      confirmed: false,
      requiresReload: false,
      revokeVerified: false,
      notice: null,
    };
    if (this.pending) {
      this.value.phase = "unknown";
      this.value.notice = {
        tone: "info",
        message: "这个用途有原提交待核对，请先查询；不会自动重发。",
      };
    }
    this.changed();
    return true;
  }

  async openCreate(purpose: ConsentPurpose): Promise<void> {
    if (this.start("create", purpose, null) && this.value?.phase !== "unknown") await this.load();
  }

  private isCurrent(consent: Consent, scope: FamilyScope): boolean {
    return this.host.currentConsents.some(
      (item) =>
        item.consentId === consent.consentId &&
        item.revision === consent.revision &&
        item.childId === scope.childId &&
        item.guardianId === scope.userId &&
        item.purpose === consent.purpose &&
        this.host.activeConsent(item),
    );
  }

  async openRevoke(consent: Consent): Promise<void> {
    const scope = this.host.scope();
    if (!scope || !this.isCurrent(consent, scope)) {
      this.host.patch({
        notice: { tone: "error", message: "只能撤回当前孩子仍有效的当前同意，请重新读取列表。" },
      });
      return;
    }
    if (this.start("revoke", consent.purpose, consent) && this.value?.phase !== "unknown")
      await this.load();
  }

  private begin(form: ConsentForm, phase: ConsentForm["phase"]): Ticket {
    this.request?.abort();
    const controller = new AbortController();
    this.request = controller;
    form.phase = phase;
    const ticket = { form, controller, generation: ++this.generation };
    this.changed();
    return ticket;
  }

  private current(ticket: Ticket): boolean {
    if (
      ticket.generation !== this.generation ||
      ticket.controller.signal.aborted ||
      this.value !== ticket.form
    )
      return false;
    if (!this.host.matches(ticket.form.scope) || !this.visible()) {
      this.close();
      return false;
    }
    return true;
  }

  private binding(form: ConsentForm): ConsentBinding {
    return { scope: form.scope, purpose: form.purpose, dataOrigin: form.child.dataOrigin };
  }

  private async authorized(ticket: Ticket): Promise<boolean> {
    const allowed = await this.host.revalidate();
    if (!this.current(ticket)) return false;
    if (!allowed) {
      this.close();
      return false;
    }
    const scope = this.host.scope();
    return scope !== null && this.host.matches(scope) && this.host.matches(ticket.form.scope);
  }

  private async load(): Promise<void> {
    const form = this.state;
    if (!form) return;
    const ticket = this.begin(form, "loading");
    try {
      if (!(await this.authorized(ticket))) return;
      if (form.action === "revoke") {
        if (!form.consent) throw contract();
        form.revokeVerified = false;
        const loaded = await revokeInputs(
          this.binding(form),
          form.consent,
          ticket.controller.signal,
        );
        if (!this.current(ticket)) return;
        if (!this.host.activeConsent(loaded.current) || !this.isCurrent(loaded.current, form.scope))
          throw new ConsentError("这项同意已不再有效，请重新读取列表。", { status: 409 });
        if ([403, 404].includes(failureStatus(loaded.error)) && !(await this.authorized(ticket)))
          return;
        form.snapshot = loaded.policy;
        form.consent = loaded.current;
        form.revokeVerified = true;
        form.confirmed = false;
        form.phase = "ready";
        form.requiresReload = false;
        form.notice = loaded.error
          ? { tone: "info", message: "历史文档暂时无法读取；仍可撤回已经核对的当前同意。" }
          : null;
        this.changed();
        return;
      }
      const next = await context(this.binding(form), ticket.controller.signal);
      if (!this.current(ticket)) return;
      const changed =
        form.context &&
        (form.context.policyVersion !== next.policyVersion ||
          form.context.currentRevision !== next.currentRevision);
      if (changed) clearPrivate(form);
      form.confirmed = false;
      form.context = next;
      form.phase = "ready";
      form.requiresReload = false;
      form.notice = changed
        ? { tone: "info", message: "文档或当前同意已变化，请重新取得确认码并主动确认。" }
        : null;
      this.changed();
    } catch (error: unknown) {
      await this.report(error, ticket);
    }
  }

  edit(field: ConsentField, value: string | boolean): void {
    const form = this.state;
    if (!form || busy(form) || form.phase === "unknown" || this.pending) return;
    if (field === "confirmed") {
      if (typeof value === "boolean") form.confirmed = value;
    } else if (typeof value === "string") form[field] = value;
    this.changed();
  }

  async submit(): Promise<void> {
    const form = this.state;
    if (!form || busy(form) || this.pending) return;
    if (
      form.requiresReload ||
      (form.action === "revoke" && !form.revokeVerified) ||
      (form.action === "create" && (!form.context || !readablePolicy(form.context)))
    ) {
      await this.load();
      return;
    }
    let payload: CreateConsentBody | null = null;
    let reason = "";
    try {
      if (form.action === "create") payload = createBody(form, this.host.now());
      else reason = revokeReason(form);
    } catch (error: unknown) {
      form.notice = {
        tone: "error",
        message: error instanceof Error ? error.message : "请核对本次确认内容。",
      };
      this.changed();
      return;
    }
    const ticket = this.begin(form, "validating");
    let pending: ConsentPending | null = null;
    try {
      if (!(await this.authorized(ticket))) return;
      const scope = this.host.scope();
      const session = this.host.session;
      if (!scope || !session || session.data.userId !== scope.userId) throw contract();
      if (payload?.expiresAt && Date.parse(payload.expiresAt) <= this.host.now())
        throw new Error("核验期间有效日期已到期，请重新选择。");
      if (form.action === "revoke" && (!form.consent || !this.isCurrent(form.consent, scope)))
        throw new ConsentError("当前同意已变化，请重新读取后再选择。", { status: 409 });
      pending = {
        actorId: scope.userId,
        childId: scope.childId,
        purpose: form.purpose,
        operationId: crypto.randomUUID(),
        consentId: form.action === "revoke" ? (form.consent?.consentId ?? null) : null,
        expectedRevision:
          form.action === "revoke"
            ? (form.consent?.revision ?? 0)
            : (form.context?.currentRevision ?? 0),
        action: form.action,
      };
      try {
        this.store.save(pending);
      } catch {
        pending = null;
        throw new Error("无法保存本次核对标识，本次尚未发送，请检查浏览器会话存储。");
      }
      if (isPendingServiceWithdrawal(pending))
        this.trackServiceWithdrawal(scope, pending.consentId);
      form.phase = "submitting";
      this.changed();
      if (!this.current(ticket)) return;
      const result = await sendConsent(
        this.binding(form),
        pending,
        payload,
        reason,
        form.consent,
        session.meta.csrfToken,
        ticket.controller.signal,
      );
      if (!this.current(ticket)) return;
      this.host.observe(result.serverTime);
      await this.finish(pending, result.message, result.consentId, result.impactJobId);
    } catch (error: unknown) {
      if (!this.current(ticket)) return;
      const uncertain =
        pending &&
        (!(error instanceof ConsentError) ||
          error.outcomeUnknown ||
          ["network", "timeout", "aborted", "contract"].includes(error.kind) ||
          error.status >= 500 ||
          error.status === 408 ||
          error.details?.code === "IDEMPOTENCY_MISMATCH");
      if (pending && !uncertain) {
        try {
          this.store.remove(pending);
        } catch {
          this.storageProblem = "本机核对标识尚未清理，请查询原结果。";
        }
      }
      if (uncertain) {
        clearPrivate(form);
        form.phase = "unknown";
        form.notice = {
          tone: "error",
          message: "提交结果尚未确认。请保留原标识查询，关闭不代表撤回原请求。",
        };
        this.changed();
      } else await this.report(error, ticket);
    }
  }

  async queryPending(): Promise<void> {
    let form = this.state;
    const pending = this.pending ?? this.pendingItems[0];
    if (!pending || (form && busy(form))) return;
    if (!form || form.purpose !== pending.purpose) {
      if (!this.start(pending.action, pending.purpose, null)) return;
      form = this.value;
    }
    if (!form) return;
    const ticket = this.begin(form, "querying");
    try {
      const serviceWithdrawal = isPendingServiceWithdrawal(pending);
      if (!this.current(ticket) || (!serviceWithdrawal && !(await this.authorized(ticket)))) return;
      const result = await recover(pending, this.binding(form), ticket.controller.signal);
      if (!this.current(ticket)) return;
      const current = serviceWithdrawal
        ? null
        : await currentConsent(this.binding(form), ticket.controller.signal);
      if (!this.current(ticket)) return;
      if (result.resolved) {
        const newer =
          pending.action === "revoke" &&
          current &&
          current.consentId !== pending.consentId &&
          this.host.activeConsent(current);
        await this.finish(
          pending,
          result.message +
            (newer ? " 这个用途另有当前有效同意，旧记录撤回不代表新同意已撤回。" : ""),
          result.consentId,
          result.impactJobId,
        );
      } else {
        clearPrivate(form);
        form.phase = "unknown";
        form.notice = { tone: "info", message: result.message };
        this.changed();
      }
    } catch (error: unknown) {
      await this.report(error, ticket, true);
    }
  }

  private async finish(
    pending: ConsentPending,
    message: string,
    consentId?: string,
    impactJobId?: string,
  ): Promise<void> {
    const scope = this.value?.scope;
    if (!scope) return;
    try {
      this.store.remove(pending);
    } catch {
      message += " 本机核对标识尚未清理，可再次查询原结果。";
    }
    const readStops = isPendingServiceWithdrawal(pending)
      ? this.trackServiceWithdrawal(scope, pending.consentId, impactJobId)
      : undefined;
    this.close();
    const generation = this.generation;
    await this.host.refreshConsents();
    readStops?.();
    if (this.generation !== generation || !this.host.matches(scope)) return;
    if (
      consentId &&
      !this.host.currentConsents.some(
        (item) => item.consentId === consentId && this.host.activeConsent(item),
      )
    )
      message = "已核对原提交；这份历史同意当前未生效，请以重新读取的当前状态为准。";
    this.host.patch({ notice: { tone: "success", message } });
    this.refreshed(scope);
  }

  private async report(error: unknown, ticket: Ticket, unresolved = false): Promise<void> {
    if (!this.current(ticket)) return;
    const status = failureStatus(error);
    if (status === 401) {
      this.close();
      this.host.reject(error);
      return;
    }
    if ([403, 404].includes(status) && !(await this.authorized(ticket))) return;
    if (!this.current(ticket)) return;
    const form = ticket.form;
    form.phase = unresolved || this.pending ? "unknown" : "error";
    form.requiresReload = status === 409;
    form.notice = {
      tone: "error",
      message: error instanceof Error ? error.message : "本次用途请求未完成，请重新读取。",
    };
    this.changed();
  }
}
