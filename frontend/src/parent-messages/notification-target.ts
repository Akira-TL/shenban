import { isPositiveInteger, isUuid } from "../grants/api/primitives.ts";
import { reportVersionPath } from "../parent-reports/navigation.ts";
import { workspacePath } from "../plans/navigation.ts";
import type { Notification } from "../training-delivery/contracts.ts";

export function notificationTarget(
  notice: Pick<Notification, "eventType" | "childId" | "resourceId" | "resourceVersion">,
) {
  const { eventType, childId, resourceId, resourceVersion } = notice;
  if (!isUuid(childId) || !isUuid(resourceId) || !isPositiveInteger(resourceVersion)) return null;
  if (eventType === "report.signed") {
    return {
      href: reportVersionPath(childId, resourceId),
      title: "评估报告已签发",
      label: "查看报告",
      icon: "file-text",
    } as const;
  }
  if (eventType === "plan.published") {
    return {
      href: workspacePath("/parent/training", childId, null, resourceId),
      title: "新的训练计划",
      label: "查看计划",
      icon: "calendar-check",
    } as const;
  }
  if (eventType === "plan.withdrawn") {
    return {
      href: workspacePath("/parent/training", childId, null, resourceId),
      title: "训练计划已撤回",
      label: "查看历史版本",
      icon: "calendar-x",
    } as const;
  }
  return null;
}
