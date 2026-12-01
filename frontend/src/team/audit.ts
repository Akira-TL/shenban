import type { ApiMeta } from "../member-invitations/contracts.ts";
import { MemberInvitationError, memberInvitationRequest } from "../member-invitations/http.ts";
import {
  isObject,
  isText,
  isTimestamp,
  isUuid,
  onlyKeys,
} from "../member-invitations/primitives.ts";
import { accessFailure, failure, type TeamWorkspace } from "./workspace.ts";

interface AuditEvent {
  readonly auditId: string;
  readonly actorId: string;
  readonly orgId: string | null;
  readonly childId: string | null;
  readonly resourceType: string;
  readonly resourceId: string;
  readonly action: string;
  readonly diff: { readonly fields: readonly string[]; readonly revision: number };
  readonly purpose: string | null;
  readonly requestId: string;
  readonly serverTime: string;
  readonly result: string;
}

function isEvent(value: unknown): value is AuditEvent {
  if (typeof value !== "object" || value === null || !("diff" in value)) return false;
  const diff = value.diff;
  return (
    "auditId" in value &&
    isUuid(value.auditId) &&
    "actorId" in value &&
    isUuid(value.actorId) &&
    "orgId" in value &&
    (value.orgId === null || isUuid(value.orgId)) &&
    "childId" in value &&
    (value.childId === null || isUuid(value.childId)) &&
    "resourceType" in value &&
    isText(value.resourceType) &&
    "resourceId" in value &&
    isUuid(value.resourceId) &&
    "action" in value &&
    isText(value.action) &&
    "purpose" in value &&
    (value.purpose === null || isText(value.purpose)) &&
    "requestId" in value &&
    isText(value.requestId) &&
    "serverTime" in value &&
    isTimestamp(value.serverTime) &&
    "result" in value &&
    isText(value.result) &&
    typeof diff === "object" &&
    diff !== null &&
    "fields" in diff &&
    Array.isArray(diff.fields) &&
    diff.fields.every(isText) &&
    "revision" in diff &&
    typeof diff.revision === "number" &&
    Number.isSafeInteger(diff.revision) &&
    diff.revision > 0
  );
}

function isEvents(value: unknown): value is readonly AuditEvent[] {
  return Array.isArray(value) && value.every(isEvent);
}

function isAuditMeta(value: unknown): value is ApiMeta {
  return (
    isObject(value) &&
    onlyKeys(value, [
      "requestId",
      "serverTime",
      "revision",
      "operationId",
      "nextCursor",
      "hasMore",
    ]) &&
    "requestId" in value &&
    isUuid(value.requestId) &&
    "serverTime" in value &&
    isTimestamp(value.serverTime) &&
    "revision" in value &&
    value.revision === null &&
    "operationId" in value &&
    value.operationId === null &&
    "nextCursor" in value &&
    "hasMore" in value &&
    ((value.hasMore === true && isText(value.nextCursor) && value.nextCursor.length <= 2048) ||
      (value.hasMore === false && value.nextCursor === null))
  );
}

const labels: Readonly<Record<string, string>> = {
  "organization.created": "建立机构",
  "membership.initialized": "建立首位管理员",
  "membership.updated": "变更成员权限",
  "membership.accepted": "成员接受邀请",
  "member_invitation.created": "创建成员邀请",
  "member_invitation.revoked": "撤销成员邀请",
  "member_invitation.accepted": "接受成员邀请",
  role: "角色",
  resources: "资源范围",
  resourceIds: "资源范围",
  actions: "可用操作",
  expiresAt: "有效期",
  status: "状态",
  reason: "撤销原因",
  acceptedBy: "接受账号",
  membershipId: "成员标识",
  activationRef: "启用依据",
  name: "名称",
  dataOrigin: "资料来源",
  orgId: "机构标识",
  policyVersion: "权限政策版本",
  createdAt: "创建时间",
  updatedAt: "更新时间",
  createdBy: "创建账号",
  revision: "版本",
};

function element<K extends keyof HTMLElementTagNameMap>(tag: K, text: string) {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

export class TeamAudit {
  private controller: AbortController | null = null;
  private orgId: string | null = null;
  private events: readonly AuditEvent[] = [];
  private cursor: string | null = null;
  private loading = false;
  private message: string | null = null;
  private generation = 0;

  constructor(
    readonly workspace: TeamWorkspace,
    readonly dialog: HTMLDialogElement,
  ) {}

  close(): void {
    this.generation++;
    this.controller?.abort();
    this.controller = null;
    this.orgId = null;
    this.events = [];
    this.cursor = null;
    this.message = null;
    this.loading = false;
    this.dialog.close();
    this.dialog.replaceChildren();
  }

  async open(): Promise<void> {
    this.close();
    this.orgId = this.workspace.state.selectedOrgId;
    if (!this.orgId) return;
    this.cursor = null;
    const loading = this.load();
    this.dialog.showModal();
    this.dialog.querySelector<HTMLElement>("#team-audit-title")?.focus();
    await loading;
  }

  async load(): Promise<void> {
    const orgId = this.orgId;
    if (!orgId || this.loading) return;
    const controller = new AbortController();
    const generation = this.generation;
    this.controller = controller;
    this.loading = true;
    this.message = null;
    this.render();
    try {
      const query = new URLSearchParams({ limit: "20" });
      if (this.cursor) query.set("cursor", this.cursor);
      const reply = await memberInvitationRequest(
        `/audit-events?${query}`,
        isEvents,
        new Headers({ "X-Organization-ID": orgId }),
        controller.signal,
        undefined,
        { metaGuard: isAuditMeta },
      );
      if (
        controller.signal.aborted ||
        this.orgId !== orgId ||
        generation !== this.generation ||
        document.hidden
      )
        return;
      const ids = new Set(this.events.map((value) => value.auditId));
      if (
        reply.data.some((value) => value.orgId !== orgId || ids.has(value.auditId)) ||
        (reply.meta.hasMore && (!reply.meta.nextCursor || reply.meta.nextCursor === this.cursor))
      )
        throw new Error("审计结果范围或分页不一致");
      this.events = [...this.events, ...reply.data];
      this.cursor = reply.meta.nextCursor;
    } catch (error: unknown) {
      if (controller.signal.aborted || this.orgId !== orgId || generation !== this.generation)
        return;
      if (accessFailure(error)) {
        this.close();
        this.workspace.reject(error);
        return;
      }
      this.message =
        error instanceof MemberInvitationError
          ? "变更记录未能完整读取，请重新读取。"
          : failure(error);
    } finally {
      if (
        this.orgId === orgId &&
        this.controller === controller &&
        generation === this.generation
      ) {
        this.loading = false;
        this.render();
      }
    }
  }

  private render(): void {
    const active = this.dialog.ownerDocument.activeElement;
    const focusedAction =
      active instanceof HTMLElement && this.dialog.contains(active) ? active.dataset.action : null;
    const focusedTitle = active?.id === "team-audit-title";
    const expanded = new Set(
      [...this.dialog.querySelectorAll<HTMLLIElement>("li[data-audit-id]")]
        .filter((value) => value.querySelector("details")?.open)
        .map((value) => value.dataset.auditId),
    );
    const heading = element("h2", "成员与邀请变更记录");
    heading.id = "team-audit-title";
    heading.tabIndex = -1;
    const description = element(
      "p",
      "每条记录来自当前机构已保存的操作。账号和资源标识可展开核对。",
    );
    description.id = "team-audit-description";
    const list = document.createElement("ol");
    list.className = "team-audit-list";
    for (const event of this.events) {
      const row = document.createElement("li");
      row.dataset.auditId = event.auditId;
      const title = element("strong", labels[event.action] ?? "其他已记录操作");
      title.title = event.action;
      const time = element("time", new Date(event.serverTime).toLocaleString("zh-CN"));
      time.dateTime = event.serverTime;
      const details = document.createElement("details");
      details.open = expanded.has(event.auditId);
      details.append(
        element("summary", `变更版本 ${event.diff.revision} · 查看标识与字段`),
        element("p", `操作账号：${event.actorId}`),
        element("p", `资源：${event.resourceId}`),
        element(
          "p",
          `变化字段：${event.diff.fields.map((value) => labels[value] ?? value).join("、")}`,
        ),
        element("p", `请求标识：${event.requestId}`),
      );
      row.append(title, time, details);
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
    close.type = "button";
    close.dataset.action = "dialog-close";
    close.className = "team-button";
    const more = element("button", this.message ? "重试读取" : "加载更多记录");
    more.type = "button";
    more.dataset.action = "audit-more";
    more.className = "team-button team-button-primary";
    more.disabled = this.loading || (!this.cursor && !this.message);
    more.hidden = !this.cursor && !this.message;
    this.dialog.setAttribute("aria-labelledby", heading.id);
    this.dialog.setAttribute("aria-describedby", description.id);
    this.dialog.setAttribute("aria-busy", String(this.loading));
    this.dialog.className = "team-dialog team-audit";
    this.dialog.replaceChildren(heading, description, list, notice, more, close);
    if (focusedTitle) heading.focus({ preventScroll: true });
    else if (focusedAction === "audit-more")
      (more.hidden || more.disabled ? close : more).focus({ preventScroll: true });
    else if (focusedAction === "dialog-close") close.focus({ preventScroll: true });
  }
}
