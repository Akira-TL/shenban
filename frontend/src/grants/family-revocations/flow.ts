import { MemberInvitationError } from "../../member-invitations/http.ts";
import { GrantError } from "../api/errors.ts";
import { sameId } from "../api/primitives.ts";
import type { FamilyInvitationBinding } from "../family-invitations/contracts.ts";
import type { FamilyScope } from "../flow/state.ts";
import type { ViewNotice } from "../view/contracts.ts";
import { writeRevocation } from "./client.ts";
import { readCurrent } from "./current.ts";
import {
  bindingFor,
  belongs,
  currentDescription,
  eligible,
  idOf,
  kindOf,
  sameSubject,
  validReason,
} from "./model.ts";
import type { FamilyResource, PendingRevocation, RevocationForm, RevocationHost } from "./model.ts";
import { forget, pendingFor, remember } from "./pending.ts";
import { checkRevocation, statusOf } from "./recovery.ts";

interface Request {
  readonly scope: FamilyScope;
  readonly form: RevocationForm | null;
  readonly binding: FamilyInvitationBinding;
  readonly controller: AbortController;
}

const storageFailure = "无法读取本机的原操作标识，请检查当前标签页的会话存储。";

function forTarget(entry: PendingRevocation, target: FamilyResource): boolean {
  return entry.kind === kindOf(target) && sameId(entry.targetId, idOf(target));
}

export class RevocationFlow {
  private form: RevocationForm | null = null;
  private request: Request | null = null;
  private readonly host: RevocationHost;
  private readonly onReload: () => Promise<void>;
  private readonly changed: () => void;
  private readonly visible: (form: RevocationForm) => boolean;

  constructor(
    host: RevocationHost,
    onReload: () => Promise<void>,
    changed: () => void,
    visible: (form: RevocationForm) => boolean = () => true,
  ) {
    this.host = host;
    this.onReload = onReload;
    this.changed = changed;
    this.visible = visible;
  }

  get state(): RevocationForm | null {
    const scope = this.request?.scope ?? this.form?.scope;
    if (scope && !this.host.matches(scope)) this.clear();
    return this.form;
  }

  get busy(): boolean {
    return this.request !== null && this.host.matches(this.request.scope);
  }

  get pending(): PendingRevocation | null {
    const scope = this.host.scope();
    if (!scope) return null;
    try {
      const items = pendingFor(scope);
      const form = this.state;
      return (form && items.find((item) => forTarget(item, form.target))) || items[0] || null;
    } catch {
      return null;
    }
  }

  private clearForm(): void {
    if (this.form) {
      this.form.reason = "";
      this.form.confirmed = false;
    }
    this.form = null;
  }

  private clear(): void {
    this.request?.controller.abort();
    this.request = null;
    this.clearForm();
  }

  close(): void {
    if (!this.form && !this.request) return;
    this.clear();
    this.changed();
  }

  private show(notice: ViewNotice): void {
    if (this.form) this.form.notice = notice;
    else this.host.patch({ notice });
    this.changed();
  }

  private newForm(scope: FamilyScope, target: FamilyResource): RevocationForm {
    return {
      scope,
      childName: this.host.state.selectedChild!.nickname,
      target,
      reason: "",
      confirmed: false,
      mode: "edit",
      retryOperationId: null,
      notice: null,
    };
  }

  open(target: FamilyResource): void {
    if (this.busy) return;
    const scope = this.host.scope();
    const binding = scope && bindingFor(this.host, scope);
    this.clear();
    if (!binding || !belongs(target, binding) || !eligible(target, this.host.now())) {
      this.show({
        tone: "error",
        message: "只能撤回这个孩子尚未接受的邀请，或撤销其他成员已验证的共同监护关系。请刷新列表。",
      });
      return;
    }
    const form = this.newForm(scope, target);
    this.form = form;
    try {
      if (pendingFor(scope).some((entry) => forTarget(entry, target))) {
        form.mode = "pending";
        form.notice = { tone: "info", message: "这个对象有一项撤销待核对，请先查询原操作。" };
      }
    } catch {
      form.mode = "blocked";
      form.notice = { tone: "error", message: storageFailure };
    }
    this.changed();
  }

  private begin(scope: FamilyScope): Request | null {
    if (this.busy) return null;
    const controller = new AbortController();
    const binding = bindingFor(this.host, scope, controller.signal);
    if (!binding) return null;
    this.request = { scope, form: this.form, binding, controller };
    this.changed();
    return this.request;
  }

  private current(request: Request): boolean {
    if (this.request !== request) return false;
    if (
      this.host.matches(request.scope) &&
      !request.controller.signal.aborted &&
      (!request.form || request.form !== this.form || this.visible(request.form))
    )
      return true;
    this.close();
    return false;
  }

  private end(request: Request): void {
    if (this.request !== request) return;
    this.request = null;
    this.changed();
  }

  private async authorized(request: Request): Promise<boolean> {
    const ok = await this.host.revalidate();
    if (!this.current(request)) return false;
    if (!ok) this.close();
    return ok;
  }

  private async denied(request: Request, error: unknown): Promise<boolean> {
    const status = statusOf(error);
    if (status === 401) {
      this.close();
      this.host.reject(
        new GrantError("会话已失效，请重新登录后核对。", { kind: "response", status }),
      );
      return true;
    }
    if (status !== 403 && status !== 404) return false;
    if (await this.authorized(request)) {
      this.clearForm();
      this.show({ tone: "error", message: "当前账号无法读取或操作这个对象，请重新核对家庭列表。" });
    }
    return true;
  }

  private async reload(request: Request): Promise<string> {
    if (!this.current(request)) return "";
    try {
      await this.onReload();
      return "";
    } catch {
      return "家庭列表刷新失败，请重新读取列表。";
    }
  }

  async submit(): Promise<void> {
    const form = this.state;
    if (!form || this.busy || (form.mode !== "edit" && form.mode !== "retry")) return;
    if (!form.confirmed || !validReason(form.reason, kindOf(form.target))) {
      this.show({ tone: "error", message: "请填写1至2000字的原因，并勾选对当前对象的确认。" });
      return;
    }
    const request = this.begin(form.scope);
    if (!request) return;
    try {
      if (!(await this.authorized(request))) return;
      const csrf = this.host.session?.meta.csrfToken;
      if (!csrf || !eligible(form.target, this.host.now())) {
        form.mode = "blocked";
        this.show({
          tone: "error",
          message: "当前会话或对象状态已变化，本次尚未发送。请刷新列表。",
        });
        return;
      }
      const retry = form.mode === "retry";
      let pending: PendingRevocation;
      try {
        const original = pendingFor(form.scope).find((item) => forTarget(item, form.target));
        if (
          retry !== Boolean(original) ||
          (original &&
            (original.expectedRevision !== form.target.revision ||
              !form.retryOperationId ||
              !sameId(original.operationId, form.retryOperationId)))
        ) {
          form.mode = original ? "pending" : "blocked";
          this.show({ tone: "error", message: "原操作标识已变化，本次尚未发送。请重新核对。" });
          return;
        }
        pending = original ?? {
          kind: kindOf(form.target),
          targetId: idOf(form.target),
          expectedRevision: form.target.revision,
          operationId: crypto.randomUUID(),
        };
        remember(form.scope, pending);
      } catch {
        this.show({
          tone: "error",
          message: "未能保存或核对本机的原操作标识，本次撤销请求尚未发送。",
        });
        return;
      }
      let receipt: FamilyResource;
      try {
        const reply = await writeRevocation(
          request.binding,
          form.target,
          pending,
          form.reason,
          csrf,
          this.host.now(),
        );
        if (!this.current(request)) return;
        receipt = reply.data;
        this.host.observe(reply.meta.serverTime);
      } catch (error: unknown) {
        if (this.current(request)) await this.writeFailure(request, form, pending, error, retry);
        return;
      }
      form.mode = "pending";
      form.reason = "";
      form.confirmed = false;
      this.changed();
      await this.reconcile(request, [pending], receipt);
    } finally {
      this.end(request);
    }
  }

  private async writeFailure(
    request: Request,
    form: RevocationForm,
    pending: PendingRevocation,
    error: unknown,
    retry: boolean,
  ): Promise<void> {
    const status = statusOf(error);
    const details = error instanceof MemberInvitationError ? error.details : null;
    const known = error instanceof MemberInvitationError || error instanceof GrantError;
    form.confirmed = false;
    if (!known || error.outcomeUnknown || details?.code === "IDEMPOTENCY_MISMATCH" || retry) {
      form.mode = "pending";
      if ((await this.denied(request, error)) || !this.current(request)) return;
      const message =
        details?.code === "IDEMPOTENCY_MISMATCH"
          ? "原标识绑定的内容与本次不同。"
          : status === 409
            ? "服务端返回409，版本或状态存在冲突。"
            : status === 410
              ? "服务端报告邀请已过期。"
              : "";
      this.show({ tone: "error", message: message + "原提交结果尚未确认，请查询原操作。" });
      return;
    }
    try {
      forget(form.scope, pending);
    } catch {
      form.mode = "pending";
      this.show({ tone: "error", message: "本次写入失败，本机原标识尚未清除，请先核对。" });
      return;
    }
    if (await this.denied(request, error)) return;
    if (!this.current(request)) return;
    if (status === 409 || status === 410) {
      form.mode = "blocked";
      const prefix =
        status === 410
          ? "邀请已过期，本次撤回未执行。"
          : details?.code === "REVISION_CONFLICT"
            ? "版本冲突，本次撤销未执行。"
            : "对象状态发生冲突，本次撤销未执行。";
      let message = prefix;
      try {
        const minimum = Math.max(pending.expectedRevision, details?.currentRevision ?? 0);
        const latest = await readCurrent(request.binding, pending, minimum);
        if (!this.current(request)) return;
        if (!sameSubject(form.target, latest.target)) throw new Error("对象不匹配");
        this.host.observe(latest.serverTime);
        form.target = latest.target;
        message += currentDescription(latest.target, latest.serverTime);
        if (
          status === 409 &&
          latest.target.revision > pending.expectedRevision &&
          eligible(latest.target, this.host.now())
        ) {
          form.mode = "edit";
          message += "原因已保留，请核对新版本后重新确认。";
        }
      } catch (readError: unknown) {
        if (!this.current(request) || (await this.denied(request, readError))) return;
        message += "当前状态未能核实，请关闭弹窗并刷新列表。";
      }
      message += await this.reload(request);
      if (this.current(request)) this.show({ tone: "error", message });
      return;
    }
    const message =
      error.kind === "input" || (error instanceof MemberInvitationError && error.kind === "aborted")
        ? "请求尚未发送，请重新核对原因和会话。"
        : status === 429
          ? "请求过于频繁，请稍后重新确认。"
          : "本次撤销未完成，请核对原因和会话后重新确认。";
    this.show({ tone: "error", message });
  }

  async queryPending(): Promise<void> {
    const scope = this.host.scope();
    if (!scope || this.busy) return;
    const form = this.state;
    let entries: readonly PendingRevocation[];
    try {
      entries = pendingFor(scope).filter((item) => !form || forTarget(item, form.target));
    } catch {
      this.show({ tone: "error", message: storageFailure });
      return;
    }
    if (!entries.length) return;
    const request = this.begin(scope);
    if (!request) return;
    try {
      if (await this.authorized(request)) await this.reconcile(request, entries);
    } finally {
      this.end(request);
    }
  }

  private async reconcile(
    request: Request,
    entries: readonly PendingRevocation[],
    receipt?: FamilyResource,
  ): Promise<void> {
    const messages: string[] = [];
    let complete = true;
    for (const entry of entries) {
      if (!this.current(request)) return;
      try {
        const result = await checkRevocation(
          request.binding,
          entry,
          (time) => {
            if (this.current(request)) this.host.observe(time);
          },
          receipt,
          this.form?.target,
        );
        if (!this.current(request)) return;
        messages.push(result.message);
        complete &&= result.complete;
        if (result.complete) {
          try {
            forget(request.scope, entry);
          } catch {
            messages.push("本机原标识清理失败，可稍后再次核对。");
            complete = false;
          }
          this.clearForm();
        } else if (
          result.retryTarget &&
          entries.length === 1 &&
          eligible(result.retryTarget, this.host.now())
        ) {
          this.form ??= this.newForm(request.scope, result.retryTarget);
          this.form.target = result.retryTarget;
          this.form.mode = "retry";
          this.form.retryOperationId = entry.operationId;
          this.form.confirmed = false;
          messages.push("如需重试，请核对原原因并重新勾选确认，将沿用原提交标识。");
        } else if (this.form) {
          this.form.mode = "pending";
          this.form.confirmed = false;
        }
      } catch (error: unknown) {
        if (!this.current(request) || (await this.denied(request, error))) return;
        messages.push("原操作与当前状态尚未核实，请稍后再查询。");
        complete = false;
      }
    }
    const refreshError = await this.reload(request);
    messages.push(refreshError);
    if (this.current(request))
      this.show({
        tone: complete && !refreshError ? "success" : "info",
        message: messages.join(""),
      });
  }
}
