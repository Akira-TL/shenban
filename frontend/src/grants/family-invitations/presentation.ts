import type { FamilyInvitation } from "./contracts.ts";

export const invitationLabels: Readonly<Record<FamilyInvitation["effectiveStatus"], string>> = {
  invited: "待接受",
  accepted: "已接受",
  expired: "已到期",
  revoked: "已撤回",
  blocked: "暂不可接受",
};

const permissionNames: ReadonlyMap<string, string> = new Map([
  ["child.read", "查看儿童档案"],
  ["report.read", "查看评估报告"],
  ["plan.read", "查看训练计划"],
  ["plan.write", "修改训练计划"],
  ["progress.read", "查看训练进度"],
]);

export function permissionsText(actions: readonly string[]): string {
  return actions.map((action) => permissionNames.get(action) ?? action).join("、");
}
