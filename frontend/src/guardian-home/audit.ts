import { isCursor, isList, isTimestamp, isUuid, sameId } from "../grants/api/primitives.ts";
import { object } from "../plans/contracts.ts";

interface Controls {
  readonly trigger: HTMLButtonElement;
  readonly dialog: HTMLDialogElement;
  readonly message: HTMLParagraphElement;
  readonly list: HTMLOListElement;
  readonly more: HTMLButtonElement;
}

interface EventRow {
  readonly auditId: string;
  readonly childId: string;
  readonly resourceType: string;
  readonly action: string;
  readonly result: string;
  readonly serverTime: string;
}

function isEvent(value: unknown): value is EventRow {
  return (
    object(value) &&
    isUuid(value.auditId) &&
    isUuid(value.childId) &&
    typeof value.resourceType === "string" &&
    typeof value.action === "string" &&
    typeof value.result === "string" &&
    isTimestamp(value.serverTime)
  );
}

function label(event: EventRow): string {
  if (event.action === "consent.revoked") return "撤回用途同意";
  if (event.action === "report.signed") return "签发专业报告";
  switch (event.resourceType) {
    case "child":
    case "child_profile":
      return "儿童档案变更";
    case "grant":
    case "object_grant":
      return "资料访问授权";
    case "consent":
      return "用途同意变更";
    case "recording":
    case "recording_upload":
      return "录音资料处理";
    case "deletion_request":
      return "资料删除申请";
    case "assessment":
    case "assessment_report":
      return "专业评估与报告";
    case "family_invitation":
      return "家庭关系变更";
    default:
      return "资料管理操作";
  }
}

function render(event: EventRow): HTMLLIElement {
  const row = document.createElement("li");
  row.dataset.auditId = event.auditId;
  const name = document.createElement("strong");
  name.textContent = label(event);
  const time = document.createElement("time");
  time.dateTime = event.serverTime;
  time.textContent = new Intl.DateTimeFormat("zh-CN", {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(new Date(event.serverTime));
  const outcome = event.result === "success" ? "已完成" : "未完成";
  row.append(name, time, document.createTextNode(outcome));
  return row;
}

export class GuardianAudit {
  private childId: string | null = null;
  private request: AbortController | null = null;
  private cursor: string | null = null;
  private rows = new Set<string>();

  constructor(private readonly view: Controls) {
    view.trigger.addEventListener("click", () => {
      if (this.childId === null || view.dialog.open) return;
      this.clear();
      view.dialog.showModal();
      void this.load(null);
    });
    view.dialog.addEventListener("close", () => {
      if (!view.dialog.open) this.clear();
    });
    view.more.addEventListener("click", () => void this.load(this.cursor));
  }

  bind(childId: string | null): void {
    this.clear();
    if (this.view.dialog.open) this.view.dialog.close();
    this.childId = childId;
    this.view.trigger.hidden = childId === null;
  }

  private clear(): void {
    this.request?.abort();
    this.request = null;
    this.cursor = null;
    this.rows.clear();
    this.view.list.replaceChildren();
    this.view.message.textContent = "";
    this.view.more.hidden = true;
    this.view.dialog.removeAttribute("aria-busy");
  }

  private async load(cursor: string | null): Promise<void> {
    const childId = this.childId;
    if (childId === null || this.request !== null || !this.view.dialog.open) return;
    const request = new AbortController();
    this.request = request;
    this.view.dialog.setAttribute("aria-busy", "true");
    this.view.more.hidden = true;
    this.view.message.textContent = "正在读取变更记录…";
    const params = new URLSearchParams({ childId, limit: "20" });
    if (cursor !== null) params.set("cursor", cursor);
    try {
      const response = await fetch(`/api/v1/audit-events?${params}`, {
        credentials: "same-origin",
        cache: "no-store",
        redirect: "error",
        signal: AbortSignal.any([request.signal, AbortSignal.timeout(10000)]),
      });
      if (this.request !== request || !this.view.dialog.open) return;
      if ([401, 403, 404].includes(response.status)) {
        this.clear();
        this.view.message.textContent = "当前账号无法查看这名儿童的变更记录。";
        return;
      }
      if (!response.ok) throw new Error("读取变更记录失败");
      const reply: unknown = await response.json();
      if (this.request !== request || !this.view.dialog.open) return;
      if (!object(reply) || !object(reply.meta) || !isList(reply.data, isEvent)) {
        throw new Error("无法核对变更记录");
      }
      const next = reply.meta.nextCursor ?? null;
      if (
        (next !== null && (!isCursor(next) || next === cursor)) ||
        reply.data.some((event) => !sameId(event.childId, childId))
      ) {
        throw new Error("变更记录范围已变化");
      }
      for (const event of reply.data) {
        if (this.rows.has(event.auditId)) continue;
        this.rows.add(event.auditId);
        this.view.list.append(render(event));
      }
      this.cursor = next;
      this.view.more.textContent = "加载更早记录";
      this.view.more.hidden = next === null;
      this.view.message.textContent = this.rows.size ? "" : "暂无变更记录。";
    } catch {
      if (this.request !== request) return;
      this.view.message.textContent = "暂时无法读取变更记录。";
      this.view.more.textContent = "重试";
      this.view.more.hidden = false;
    } finally {
      if (this.request === request) {
        this.request = null;
        this.view.dialog.removeAttribute("aria-busy");
      }
    }
  }
}
