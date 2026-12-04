export const navigation = {
  overview: { path: "/ops", label: "模型总览", icon: "house" },
  models: { path: "/ops/model-versions", label: "模型版本管理", icon: "stack" },
  training: { path: "/ops/training", label: "训练任务", icon: "clipboard-text" },
  datasets: { path: "/ops/datasets", label: "数据集管理", icon: "database" },
  monitoring: { path: "/ops/monitoring", label: "服务与识别监控", icon: "pulse" },
  releases: { path: "/ops/releases", label: "模型发布与审核", icon: "list-checks" },
  logs: { path: "/ops/logs", label: "运行日志", icon: "file-text" },
  members: { path: "/ops/members", label: "权限与成员", icon: "users" },
} as const;

export type Page = keyof typeof navigation;

export function pathFor(page: Page, orgId?: string, params?: URLSearchParams): string {
  const query = new URLSearchParams(params);
  if (orgId && page !== "training" && page !== "datasets" && page !== "members")
    query.set("orgId", orgId);
  const { path } = navigation[page];
  return query.size ? `${path}?${query}` : path;
}
