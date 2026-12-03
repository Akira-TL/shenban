import { isUuid } from "../grants/api/primitives.ts";
import { childPath, requestedChild } from "../parent-overview/selection.ts";
import { isCalendarDay } from "../parent-trends/dates.ts";
import { reportsPath, selectedWeek } from "./contracts.ts";

const sources = new Map([
  ["/parent", "家长首页"],
  ["/parent/analysis", "音节分析"],
  ["/parent/trends", "能力成长趋势"],
  ["/parent/messages", "消息"],
  ["/parent/reports", "周报告"],
]);

export function requestedReportVersion(search: string): string | null | undefined {
  const versions = new URLSearchParams(search).getAll("reportVersionId");
  if (versions.length === 0) return null;
  return versions.length === 1 && isUuid(versions[0]) ? versions[0].toLowerCase() : undefined;
}

export function reportVersionPath(childId: string | null, reportVersionId: string): string {
  const query = new URLSearchParams();
  if (childId) query.set("childId", childId);
  query.set("reportVersionId", reportVersionId);
  return `/parent/reports?${query}`;
}

export function reportReturn(referrer: string, origin: string, childId: string | null) {
  const source = URL.canParse(referrer) ? new URL(referrer) : null;
  const label = source?.origin === origin ? sources.get(source.pathname) : undefined;
  if (!source || !label) return { href: childPath("/parent", childId), label: "家长首页" };
  const { pathname, search, searchParams } = source;
  if (pathname === "/parent/messages") {
    return { href: childPath(pathname, requestedChild(search) ?? null), label };
  }
  if (pathname === "/parent/reports") {
    if (requestedReportVersion(search) !== null)
      return { href: childPath("/parent", childId), label: "家长首页" };
    const sourceChild = requestedChild(search);
    return { href: reportsPath(sourceChild ?? childId, selectedWeek(search)), label };
  }
  if (
    childId &&
    requestedChild(search) === childId &&
    (pathname === "/parent/analysis" || pathname === "/parent/trends")
  ) {
    const starts = searchParams.getAll("start");
    const ends = searchParams.getAll("end");
    const [start] = starts;
    const [end] = ends;
    if (
      starts.length === 1 &&
      ends.length === 1 &&
      isCalendarDay(start) &&
      isCalendarDay(end) &&
      start <= end
    ) {
      return { href: `${pathname}?${new URLSearchParams({ childId, start, end })}`, label };
    }
  }
  return { href: childPath(pathname, childId), label };
}
