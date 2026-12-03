import type {
  AuditDetailState,
  AuditView,
  MemberPermissions,
  PermissionChange,
} from "./contracts.ts";
import { changedPermissionFields } from "./guards.ts";
import {
  actionLabels,
  auditLabel,
  auditTime,
  element,
  roleLabels,
  statusLabels,
} from "./labels.ts";

interface DetailActions {
  readonly close: () => void;
  readonly retry: () => void;
}

function button(id: string, label: string, action: () => void): HTMLButtonElement {
  const node = element("button", label);
  node.id = id;
  node.type = "button";
  node.className = "team-button";
  node.addEventListener("click", action);
  return node;
}

function identity(label: string, value: string): HTMLParagraphElement {
  const node = element("p", `${label}：`);
  node.append(element("code", value));
  return node;
}

export function auditEventSummary(event: AuditView): HTMLElement {
  const summary = element("div", "");
  summary.className = "team-audit-event-summary";
  const time = element("p", "操作时间：");
  time.append(auditTime(event.serverTime));
  summary.append(
    element("p", `操作：${auditLabel(event.action)}`),
    time,
    identity("操作账号", event.actorId),
    identity("资源标识", event.resourceId),
    element(
      "p",
      `变化字段：${event.diff.fields.length ? event.diff.fields.map(auditLabel).join("、") : "无"}`,
    ),
    element("p", `记录版本：${event.diff.revision}`),
    element(
      "p",
      `结果：${event.result === "success" ? "成功" : `其他已记录结果（${event.result}）`}`,
    ),
    identity("请求标识", event.requestId),
  );
  return summary;
}

type PermissionField = "role" | "resources" | "actions" | "expiresAt" | "status" | "revision";

function list(
  values: readonly string[],
  kind: "resources" | "actions",
  orgId: string,
): HTMLElement {
  if (!values.length) return element("p", kind === "resources" ? "无资源范围" : "无可用操作");
  const node = element("ul", "");
  for (const value of values) {
    const label =
      kind === "resources"
        ? value === orgId
          ? "本机构"
          : "资源标识"
        : (actionLabels.get(value) ?? "其他操作标识");
    const item = element("li", `${label}：`);
    item.append(element("code", value));
    node.append(item);
  }
  return node;
}

function permissionValue(
  field: PermissionField,
  value: MemberPermissions,
  orgId: string,
): HTMLElement {
  switch (field) {
    case "role":
      return element("span", roleLabels[value.role]);
    case "status":
      return element("span", statusLabels[value.status]);
    case "revision":
      return element("span", String(value.revision));
    case "expiresAt":
      return auditTime(value.expiresAt);
    case "resources":
      return list(value.resourceIds, field, orgId);
    case "actions":
      return list(value.actions, field, orgId);
  }
}

function comparison(change: PermissionChange, orgId: string): HTMLElement {
  const container = element("div", "");
  container.className = "team-audit-comparison";
  container.tabIndex = 0;
  container.setAttribute("role", "region");
  container.setAttribute("aria-label", "权限前后值，可左右滚动查看");
  const table = document.createElement("table");
  table.append(element("caption", "该次操作的权限前后值"));
  const header = document.createElement("thead");
  const headings = document.createElement("tr");
  for (const label of ["权限项目", "变更前", "变更后"]) {
    const cell = element("th", label);
    cell.scope = "col";
    headings.append(cell);
  }
  header.append(headings);
  const body = document.createElement("tbody");
  const changed = changedPermissionFields(change);
  const fields: readonly PermissionField[] = [
    "role",
    "resources",
    "actions",
    "expiresAt",
    "status",
    "revision",
  ];
  for (const field of fields) {
    const row = document.createElement("tr");
    const modified = field === "revision" || changed.includes(field);
    row.dataset.changed = String(modified);
    const label = element("th", `${auditLabel(field)}${modified ? "（已变更）" : "（未变更）"}`);
    label.scope = "row";
    row.append(label);
    for (const value of [change.before, change.after]) {
      const cell = document.createElement("td");
      cell.append(permissionValue(field, value, orgId));
      row.append(cell);
    }
    body.append(row);
  }
  table.append(header, body);
  container.append(table);
  return container;
}

export function renderAuditDetail(
  state: AuditDetailState,
  actions: DetailActions,
  orgId: string,
  metadataOpen = false,
): HTMLElement {
  const panel = element("section", "");
  panel.id = "team-audit-detail";
  panel.className = "team-audit-detail";
  panel.setAttribute("aria-labelledby", "team-audit-detail-title");
  panel.setAttribute("aria-busy", String(state.phase === "loading"));
  const title = element("h3", "变更详情");
  title.id = "team-audit-detail-title";
  title.tabIndex = -1;
  panel.append(title);
  if (state.phase === "ready") {
    const { event, permissionChange } = state.reply.data;
    const lead = element("p", "");
    lead.className = "team-audit-detail-lead";
    lead.append(element("strong", auditLabel(event.action)), auditTime(event.serverTime));
    panel.append(lead);
    if (permissionChange) {
      panel.append(
        element("p", "以下为该次操作提交时的权限快照，不代表当前访问资格。"),
        comparison(permissionChange, orgId),
      );
    } else panel.append(element("p", "此事件未提供权限前后值，仅展示已保存的事件信息。"));
    const metadata = document.createElement("details");
    metadata.id = "team-audit-detail-metadata";
    metadata.open = metadataOpen;
    const summary = element("summary", "查看操作与读取信息");
    summary.id = "team-audit-detail-metadata-summary";
    metadata.append(summary, auditEventSummary(event));
    if (permissionChange) {
      metadata.append(
        identity("成员标识", permissionChange.membershipId),
        identity("操作标识", permissionChange.operationId),
      );
      if (permissionChange.policyVersion !== null)
        metadata.append(identity("权限政策引用", permissionChange.policyVersion));
      if (permissionChange.suspensionEventId)
        metadata.append(identity("停用事件标识", permissionChange.suspensionEventId));
    }
    const readTime = element("p", "本次服务端读取时间：");
    readTime.append(auditTime(state.reply.meta.serverTime));
    metadata.append(readTime, identity("本次读取请求标识", state.reply.meta.requestId));
    panel.append(metadata);
  } else {
    const notice = element(
      "p",
      state.phase === "loading" ? "正在读取该条变更详情…" : state.message,
    );
    notice.setAttribute("role", state.phase === "loading" ? "status" : "alert");
    panel.append(notice);
    if (state.phase !== "loading" && state.requestId)
      panel.append(identity("读取请求标识", state.requestId));
    if (state.phase === "error")
      panel.append(button("team-audit-detail-retry", "重新读取详情", actions.retry));
  }
  panel.append(
    button(
      "team-audit-detail-close",
      state.phase === "loading" ? "取消读取" : "关闭详情",
      actions.close,
    ),
  );
  return panel;
}
