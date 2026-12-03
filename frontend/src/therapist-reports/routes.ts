import { isUuid, sameId } from "../grants/api/primitives.ts";
import { PlanError } from "../plans/api.ts";
import {
  invalidReport,
  readReportDraft,
  readReports,
  readReportVersion,
} from "../professional-reports/api.ts";
import type { ReportVersion } from "../professional-reports/contracts.ts";
import { sameRevision } from "../professional-reports/writes.ts";
import { lostReportAccess, type ReportContext } from "./scope.ts";

const path = "/therapist/reports";
const parameters = ["orgId", "childId", "reportId", "reportVersionId"] as const;

export type ReportLocation = Partial<Record<(typeof parameters)[number], string>>;

export function reportPath(address: ReportLocation = {}): string {
  const query = new URLSearchParams();
  for (const key of parameters) {
    const value = address[key];
    if (value) query.set(key, value);
  }
  return query.size ? `${path}?${query}` : path;
}

export function reportLocation(): ReportLocation {
  const query = new URLSearchParams(location.search);
  const address: ReportLocation = {};
  for (const key of parameters) {
    const values = query.getAll(key);
    if (!values.length) continue;
    const [id] = values;
    if (values.length !== 1 || !isUuid(id))
      throw new PlanError("链接中的机构、儿童或报告标识无效。", 422);
    address[key] = id.toLowerCase();
  }
  return address;
}

export function checkCursor(nextCursor: string | null, visited: Set<string>): string | null {
  if (nextCursor && visited.has(nextCursor))
    throw new PlanError("报告列表返回了重复的分页位置，请重新读取。");
  if (nextCursor) visited.add(nextCursor);
  return nextCursor;
}

export async function readSelection(
  context: ReportContext,
  { reportId, reportVersionId }: ReportLocation,
): Promise<ReportVersion | null> {
  const { scope, signal, signedOnly } = context;
  const options = { ...scope, signal, signedOnly };
  if (reportVersionId) {
    const version = await readReportVersion(reportVersionId, options);
    if (reportId && !sameId(reportId, version.reportId)) throw invalidReport();
    if (!signedOnly && !version.actions.length) {
      try {
        const current = await readReportDraft(scope, version.reportId, signal);
        if (sameRevision(version, current)) return { ...version, actions: current.actions };
      } catch (error) {
        signal.throwIfAborted();
        if (lostReportAccess(error)) throw error;
      }
    }
    return version;
  }
  if (!reportId) return null;
  if (!signedOnly) return readReportDraft(scope, reportId, signal);
  const visited = new Set<string>();
  let cursor: string | null = null;
  do {
    const page = await readReports(scope.childId, {
      ...options,
      status: "signed",
      cursor,
      limit: 20,
    });
    const selected = page.reports.find((item) => sameId(item.reportId, reportId));
    if (selected) {
      const version = await readReportVersion(selected.reportVersionId, options);
      if (!sameId(version.reportId, reportId)) throw invalidReport();
      return version;
    }
    cursor = checkCursor(page.nextCursor, visited);
  } while (cursor);
  throw new PlanError("没有找到当前范围可读取的已签发版本。", 404);
}
