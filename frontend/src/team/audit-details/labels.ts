import type { MemberRole, MemberStatus } from "../../members/contracts.ts";

export const auditLabels: ReadonlyMap<string, string> = new Map([
  ["organization.created", "建立机构"],
  ["membership.initialized", "建立首位管理员"],
  ["membership.updated", "变更成员权限"],
  ["membership.accepted", "成员接受邀请"],
  ["member_invitation.created", "创建成员邀请"],
  ["member_invitation.revoked", "撤销成员邀请"],
  ["member_invitation.accepted", "接受成员邀请"],
  ["role", "角色"],
  ["resources", "资源范围"],
  ["resourceIds", "资源范围"],
  ["actions", "可用操作"],
  ["expiresAt", "有效期"],
  ["status", "状态"],
  ["reason", "撤销原因"],
  ["acceptedBy", "接受账号"],
  ["membershipId", "成员标识"],
  ["activationRef", "启用依据"],
  ["name", "名称"],
  ["dataOrigin", "资料来源"],
  ["orgId", "机构标识"],
  ["policyVersion", "权限政策版本"],
  ["createdAt", "创建时间"],
  ["updatedAt", "更新时间"],
  ["createdBy", "创建账号"],
  ["revision", "版本"],
]);

export const roleLabels: Readonly<Record<MemberRole, string>> = {
  therapist: "康复师",
  collaborator: "协同人员",
  teacher: "教师",
  algorithm: "算法研发",
  annotator: "数据标注",
  support: "运营支持",
  reviewer: "审核员",
  release_executor: "发布执行人",
  admin: "管理员",
};

export const statusLabels: Readonly<Record<MemberStatus, string>> = {
  invited: "待接受",
  active: "有效",
  suspended: "已停用",
  expired: "已过期",
};

export const actionLabels: ReadonlyMap<string, string> = new Map([
  ["members.read", "查看成员"],
  ["members.invite", "邀请成员"],
  ["members.update", "修改成员权限"],
  ["audit.read", "查看变更记录"],
]);

export function auditLabel(value: string): string {
  return auditLabels.get(value) ?? `其他已记录项目（${value}）`;
}

export function element<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  text: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

export function auditTime(value: string): HTMLTimeElement {
  const node = element("time", new Date(value).toLocaleString("zh-CN", { timeZoneName: "short" }));
  node.dateTime = value;
  node.title = value;
  return node;
}
