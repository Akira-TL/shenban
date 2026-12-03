import { isUuid, sameId } from "../../grants/api/primitives.ts";
import { PlanError } from "../../plans/api.ts";
import { isDay } from "../../plans/contracts.ts";

export const childrenRoute = "/collaboration/children";
const overviewRoute = "/collaboration";

export interface Dates {
  readonly start: string;
  readonly end: string;
}

export interface ChildrenAddress {
  readonly orgId: string | null;
  readonly groupId?: string | null;
  readonly childId?: string | null;
  readonly dates?: Dates | null;
}

export function readAddress(search: string): ChildrenAddress {
  const query = new URLSearchParams(search);
  function id(key: "orgId" | "groupId" | "childId"): string | null {
    const values = query.getAll(key);
    if (!values.length) return null;
    const [value] = values;
    if (values.length !== 1 || !isUuid(value)) {
      throw new PlanError("链接中的机构、班组或儿童编号无效。", 422);
    }
    return value.toLowerCase();
  }
  const start = query.get("start");
  const end = query.get("end");
  let dates: Dates | null = null;
  if (start !== null || end !== null) {
    if (
      query.getAll("start").length !== 1 ||
      query.getAll("end").length !== 1 ||
      !isDay(start) ||
      !isDay(end) ||
      end < start
    ) {
      throw new PlanError("链接中的统计日期无效，请从数据总览重新选择。", 422);
    }
    dates = { start, end };
  }
  const orgId = id("orgId");
  const groupId = id("groupId");
  const childId = id("childId");
  if (!orgId && (groupId || childId)) {
    throw new PlanError("请选择班组及儿童所属的机构。", 422);
  }
  return { orgId, groupId, childId, dates };
}

function withAddress(path: string, { orgId, groupId, childId, dates }: ChildrenAddress): string {
  const query = new URLSearchParams();
  if (orgId) query.set("orgId", orgId);
  if (groupId) query.set("groupId", groupId);
  if (childId) query.set("childId", childId);
  if (dates) {
    query.set("start", dates.start);
    query.set("end", dates.end);
  }
  return query.size ? `${path}?${query}` : path;
}

export function childrenPath(address: ChildrenAddress): string {
  return withAddress(childrenRoute, address);
}

export function overviewPath(address: ChildrenAddress): string {
  return withAddress(overviewRoute, { ...address, childId: null });
}

export function batchesPath(address: ChildrenAddress): string {
  return withAddress("/collaboration/batches", address);
}

export function tasksPath(address: ChildrenAddress): string {
  return withAddress("/collaboration/tasks", address);
}

export function archivePath(orgId: string, childId: string): string {
  return withAddress("/therapist/children", { orgId, childId });
}

export function archiveSource(): ChildrenAddress | null {
  if (!document.referrer) return null;
  const source = new URL(document.referrer);
  if (source.origin !== location.origin || source.pathname !== childrenRoute) return null;
  try {
    const address = readAddress(source.search);
    const target = readAddress(location.search);
    return address.orgId && target.childId && sameId(address.orgId, target.orgId ?? "")
      ? { ...address, childId: target.childId }
      : null;
  } catch {
    return null;
  }
}
