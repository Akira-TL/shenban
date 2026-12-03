import { sameId } from "../grants/api/primitives.ts";
import { PlanError, request } from "../plans/api.ts";
import { isReportVersion } from "./guards.ts";
import type {
  ReportListOptions,
  ReportPage,
  ReportReadOptions,
  ReportScope,
  ReportVersion,
  ReportVersionOptions,
} from "./contracts.ts";

export type { ReportPage, ReportStatus, ReportVersion } from "./contracts.ts";

type Reply = Awaited<ReturnType<typeof request>>;

export function invalidReport(): PlanError {
  return new PlanError("报告内容、授权范围或版本与当前请求不一致，请重新核对。");
}

export async function reportRequest(
  path: string,
  options: ReportReadOptions,
  init?: RequestInit,
  expectedStatus = 200,
): Promise<Reply> {
  const { signal } = options;
  signal.throwIfAborted();
  try {
    return await request(path, options.orgId ?? null, signal, init, expectedStatus);
  } finally {
    signal.throwIfAborted();
  }
}

function matches(report: ReportVersion, options: ReportVersionOptions): boolean {
  const readOnly = options.orgId === undefined || options.signedOnly;
  return (
    (options.childId === undefined || sameId(report.childId, options.childId)) &&
    (options.orgId === undefined || sameId(report.orgId, options.orgId)) &&
    (!readOnly || (report.status === "signed" && report.actions.length === 0))
  );
}

export async function readReports(
  childId: string,
  options: ReportListOptions,
): Promise<ReportPage> {
  const query = new URLSearchParams();
  if (options.start !== undefined) query.set("start", options.start);
  if (options.end !== undefined) query.set("end", options.end);
  if (options.status !== undefined) query.set("status", options.status);
  if (options.cursor != null) query.set("cursor", options.cursor);
  if (options.limit !== undefined) query.set("limit", String(options.limit));
  const path = `/children/${encodeURIComponent(childId)}/reports`;
  const reply = await reportRequest(query.size ? `${path}?${query}` : path, options);
  const { data, meta } = reply;
  if (
    !Array.isArray(data) ||
    !data.every(
      (report: unknown): report is ReportVersion =>
        isReportVersion(report) &&
        matches(report, { ...options, childId }) &&
        (options.status === undefined || options.status === report.status),
    )
  )
    throw invalidReport();
  return { reports: data, nextCursor: meta.nextCursor };
}

export function versionFromReply(reply: Reply, options: ReportVersionOptions): ReportVersion {
  const { data, meta } = reply;
  if (
    !isReportVersion(data) ||
    !matches(data, options) ||
    meta.hasMore ||
    (meta.revision != null && meta.revision !== data.revision)
  )
    throw invalidReport();
  return data;
}

export async function readReportVersion(
  reportVersionId: string,
  options: ReportVersionOptions,
): Promise<ReportVersion> {
  const path = `/report-versions/${encodeURIComponent(reportVersionId)}`;
  const report = versionFromReply(await reportRequest(path, options), options);
  if (!sameId(report.reportVersionId, reportVersionId)) throw invalidReport();
  return report;
}

export async function readReportDraft(
  scope: ReportScope,
  reportId: string,
  signal: AbortSignal,
): Promise<ReportVersion> {
  const options = { ...scope, signal };
  const path = `/reports/${encodeURIComponent(reportId)}/draft`;
  const report = versionFromReply(await reportRequest(path, options), options);
  if (!sameId(report.reportId, reportId)) throw invalidReport();
  return report;
}
