import { childPath, requestedChild } from "../parent-overview/selection.ts";
import { isCalendarDay } from "../parent-trends/dates.ts";

const sources = new Map([
  ["/parent", "家长首页"],
  ["/parent/analysis", "音节分析"],
  ["/parent/trends", "能力成长趋势"],
  ["/parent/messages", "消息"],
]);

export function reportReturn(referrer: string, origin: string, childId: string | null) {
  const source = URL.canParse(referrer) ? new URL(referrer) : null;
  const label = source?.origin === origin ? sources.get(source.pathname) : undefined;
  if (!source || !label) return { href: childPath("/parent", childId), label: "家长首页" };
  const { pathname, search, searchParams } = source;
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
