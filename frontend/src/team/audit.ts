import { readAuditPage } from "./audit-details/api.ts";
import type { AuditScope, AuditView } from "./audit-details/contracts.ts";
import { AuditDetailLoader, sameAuditScope } from "./audit-details/controller.ts";
import { auditLabel, auditTime, element } from "./audit-details/labels.ts";
import { auditEventSummary, renderAuditDetail } from "./audit-details/view.ts";
import { accessFailure, failure, type TeamWorkspace } from "./workspace.ts";
import "./audit-details/detail.css";

export class TeamAudit {
  private controller: AbortController | null = null;
  private context: AuditScope | null = null;
  private events: readonly AuditView[] = [];
  private cursor: string | null = null;
  private loading = false;
  private message: string | null = null;
  private generation = 0;
  private readonly details: AuditDetailLoader;

  constructor(
    readonly workspace: TeamWorkspace,
    readonly dialog: HTMLDialogElement,
  ) {
    this.details = new AuditDetailLoader({
      scope: () =>
        this.dialog.open && !document.hidden && sameAuditScope(this.context, this.scope())
          ? this.context
          : null,
      changed: () => this.render(),
      expired: (error) => {
        this.close();
        this.workspace.reject(error);
      },
      denied: (error) => {
        this.close();
        this.workspace.reject(error);
      },
    });
  }

  private scope(): AuditScope | null {
    const { session, state } = this.workspace;
    const orgId = state.selectedOrgId;
    const member = session?.data.memberships.find((value) => value.orgId === orgId);
    if (
      !session ||
      !orgId ||
      !member ||
      state.phase !== "ready" ||
      state.actor?.userId !== session.data.userId ||
      member.status !== "active" ||
      Date.parse(member.expiresAt) <= this.workspace.now() ||
      Date.parse(session.meta.sessionExpiresAt) <= this.workspace.now()
    )
      return null;
    return {
      orgId,
      userId: session.data.userId,
      sessionId: session.meta.sessionId,
      identityProvider: session.data.identityProvider,
      identitySubject: session.data.identitySubject,
      membershipId: member.membershipId,
      membershipRevision: member.revision,
    };
  }

  close(): void {
    const restore = this.dialog.open;
    this.generation++;
    const generation = this.generation;
    this.controller?.abort();
    this.controller = null;
    this.details.close(false);
    this.context = null;
    this.events = [];
    this.cursor = null;
    this.message = null;
    this.loading = false;
    this.dialog.close();
    this.dialog.replaceChildren();
    if (restore)
      queueMicrotask(() => {
        if (generation !== this.generation || this.dialog.open || !this.scope()) return;
        const trigger = this.dialog.ownerDocument.querySelector<HTMLButtonElement>(
          'button[data-action="audit"]',
        );
        if (trigger && !trigger.disabled) trigger.focus({ preventScroll: true });
      });
  }

  async open(): Promise<void> {
    this.close();
    this.context = this.scope();
    if (!this.context) return;
    this.render();
    this.dialog.showModal();
    const loading = this.load();
    this.dialog.querySelector<HTMLElement>("#team-audit-title")?.focus();
    await loading;
  }

  private current(controller: AbortController, generation: number): boolean {
    if (
      controller.signal.aborted ||
      generation !== this.generation ||
      this.controller !== controller
    )
      return false;
    if (!sameAuditScope(this.context, this.scope()) || document.hidden || !this.dialog.open) {
      this.close();
      return false;
    }
    return true;
  }

  async load(): Promise<void> {
    const context = this.context;
    if (!context || this.loading || !sameAuditScope(context, this.scope()) || !this.dialog.open)
      return;
    const controller = new AbortController();
    const generation = this.generation;
    this.controller = controller;
    this.loading = true;
    this.message = null;
    this.render();
    try {
      const reply = await readAuditPage(context.orgId, this.cursor, controller.signal);
      if (!this.current(controller, generation)) return;
      const ids = new Set(this.events.map((value) => value.auditId));
      if (
        reply.data.some((value) => ids.has(value.auditId)) ||
        (reply.meta.hasMore && (!reply.meta.nextCursor || reply.meta.nextCursor === this.cursor))
      )
        throw new Error("审计结果分页不一致");
      this.events = [...this.events, ...reply.data];
      this.cursor = reply.meta.nextCursor;
    } catch (error: unknown) {
      if (!this.current(controller, generation)) return;
      if (accessFailure(error)) {
        this.close();
        this.workspace.reject(error);
        return;
      }
      this.message = failure(error);
    } finally {
      if (this.current(controller, generation)) {
        this.loading = false;
        this.render();
      }
    }
  }

  private showDetail(event: AuditView): void {
    if (!sameAuditScope(this.context, this.scope()) || !this.dialog.open) {
      this.close();
      return;
    }
    void this.details.open(event);
    this.dialog.querySelector<HTMLElement>("#team-audit-detail-title")?.focus();
  }

  private closeDetail(): void {
    const auditId = this.details.state?.event.auditId;
    this.details.close();
    if (auditId) this.dialog.querySelector<HTMLElement>(`#team-audit-view-${auditId}`)?.focus();
  }

  private render(): void {
    if (!this.context) return;
    if (!sameAuditScope(this.context, this.scope())) {
      this.close();
      return;
    }
    const active = this.dialog.ownerDocument.activeElement;
    const focused =
      active instanceof HTMLElement && this.dialog.contains(active) ? active.id : null;
    const scrollTop = this.dialog.scrollTop;
    const expanded = new Set(
      [...this.dialog.querySelectorAll<HTMLDetailsElement>("details[open]")].map(
        (value) => value.id,
      ),
    );
    const heading = element("h2", "成员与邀请变更记录");
    heading.id = "team-audit-title";
    heading.tabIndex = -1;
    const description = element(
      "p",
      "每条记录来自当前机构已保存的操作。选择“查看变更”可读取该次操作详情。",
    );
    description.id = "team-audit-description";
    const list = document.createElement("ol");
    list.className = "team-audit-list";
    const state = this.details.state;
    for (const event of this.events) {
      const row = document.createElement("li");
      row.dataset.auditId = event.auditId;
      const title = element("strong", auditLabel(event.action));
      title.id = `team-audit-event-${event.auditId}`;
      const details = document.createElement("details");
      details.id = `team-audit-summary-${event.auditId}`;
      details.open = expanded.has(details.id);
      const summary = element("summary", `变更版本 ${event.diff.revision} · 查看标识与字段`);
      summary.id = `team-audit-summary-button-${event.auditId}`;
      details.append(summary, auditEventSummary(event));
      const view = element("button", "查看变更");
      view.id = `team-audit-view-${event.auditId}`;
      view.type = "button";
      view.className = "team-button";
      view.setAttribute("aria-controls", "team-audit-detail");
      view.setAttribute("aria-expanded", String(state?.event.auditId === event.auditId));
      view.setAttribute("aria-describedby", title.id);
      view.addEventListener("click", () => this.showDetail(event));
      row.append(title, auditTime(event.serverTime), view, details);
      list.append(row);
    }
    const notice = element(
      "p",
      this.loading
        ? "正在读取真实变更记录…"
        : (this.message ?? (this.events.length ? "" : "当前机构暂无变更记录。")),
    );
    notice.setAttribute("role", this.message ? "alert" : "status");
    const close = element("button", "关闭");
    close.id = "team-audit-close";
    close.type = "button";
    close.dataset.action = "dialog-close";
    close.className = "team-button";
    const more = element("button", this.message ? "重试读取" : "加载更多记录");
    more.id = "team-audit-more";
    more.type = "button";
    more.dataset.action = "audit-more";
    more.className = "team-button team-button-primary";
    more.disabled = this.loading || (!this.cursor && !this.message);
    more.hidden = !this.cursor && !this.message;
    this.dialog.setAttribute("aria-labelledby", heading.id);
    this.dialog.setAttribute("aria-describedby", description.id);
    this.dialog.setAttribute("aria-busy", String(this.loading));
    this.dialog.className = "team-dialog team-audit";
    this.dialog.replaceChildren(heading, description);
    if (state)
      this.dialog.append(
        renderAuditDetail(
          state,
          {
            close: () => this.closeDetail(),
            retry: () => this.showDetail(state.event),
          },
          this.context.orgId,
          expanded.has("team-audit-detail-metadata"),
        ),
      );
    else {
      const placeholder = element("section", "");
      placeholder.id = "team-audit-detail";
      placeholder.hidden = true;
      this.dialog.append(placeholder);
    }
    this.dialog.append(list, notice, more, close);
    const previous = focused ? this.dialog.querySelector<HTMLElement>(`#${focused}`) : null;
    if (previous && !previous.hidden && !previous.matches(":disabled"))
      previous.focus({ preventScroll: true });
    else if (focused) close.focus({ preventScroll: true });
    this.dialog.scrollTop = scrollTop;
  }
}
