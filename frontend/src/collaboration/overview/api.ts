import { sameId } from "../../grants/api/primitives.ts";
import { samePeriod, type Period } from "../../parent-overview/contracts.ts";
import { customQuery } from "../../parent-trends/dates.ts";
import { PlanError, request } from "../../plans/api.ts";
import {
  isGroups,
  isOrganizationMetrics,
  type Groups,
  type OrganizationMetrics,
} from "./contracts.ts";

export async function readGroups(orgId: string, signal: AbortSignal): Promise<Groups> {
  const reply = await request(`/organizations/${orgId}/groups`, orgId, signal);
  signal.throwIfAborted();
  if (!isGroups(reply.data) || !sameId(reply.data.orgId, orgId) || reply.meta.hasMore) {
    throw new PlanError("暂时无法核对机构与班组资料。");
  }
  return reply.data;
}

export async function readMetrics(
  orgId: string,
  groupId: string | null,
  period: Period,
  signal: AbortSignal,
): Promise<OrganizationMetrics> {
  const { start, end, granularity } = customQuery({ kind: "custom", ...period });
  const query = new URLSearchParams({ start, end, granularity });
  if (groupId !== null) query.set("groupId", groupId);
  const reply = await request(`/organizations/${orgId}/metrics?${query}`, orgId, signal);
  signal.throwIfAborted();
  const { data } = reply;
  if (
    !isOrganizationMetrics(data) ||
    !sameId(data.orgId, orgId) ||
    data.childId != null ||
    (groupId === null ? data.groupId !== null : !data.groupId || !sameId(data.groupId, groupId)) ||
    !samePeriod(data.period, period) ||
    data.granularity !== granularity ||
    reply.meta.hasMore
  ) {
    throw new PlanError("统计响应与当前机构、班组或周期无法核对。");
  }
  return data;
}
