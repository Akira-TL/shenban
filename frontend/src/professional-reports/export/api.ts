import { isErrorResponse } from "../../account/contracts.ts";
import { browserRequest } from "../../expression-records/api.ts";
import { writeHeaders } from "../../grants/api/input.ts";
import { sameId } from "../../grants/api/primitives.ts";
import {
  isList,
  isObject,
  isPositiveInteger,
  isTimestamp,
  isUuid,
  onlyKeys,
  unique,
} from "../../member-invitations/primitives.ts";
import { PlanError } from "../../plans/api.ts";
import { reportRequest } from "../api.ts";

const mimeTypes = { json: "application/json", pdf: "application/pdf" } as const;
const statuses = ["queued", "running", "completed", "failed", "expired"] as const;

export type ExportFormat = keyof typeof mimeTypes;

export interface ExportScope {
  readonly childId: string;
  readonly reportVersionId: string;
  readonly requesterId: string;
  readonly orgId?: string;
}

export interface ExportOptions {
  readonly childId: string;
  readonly reportVersionId: string;
  readonly formats: readonly ExportFormat[];
  readonly errorCode: string | null;
}

export interface ExportOperation {
  readonly key: string;
  readonly format: ExportFormat;
  readonly purpose: string;
}

interface ExportJob {
  readonly exportId: string;
  readonly requesterId: string;
  readonly childId: string;
  readonly resourceType: "report_versions";
  readonly filterSnapshot: { readonly reportVersionId: string };
  readonly format: ExportFormat;
  readonly purpose: string;
  readonly status: (typeof statuses)[number];
  readonly expiresAt: string;
  readonly fileRef: string | null;
  readonly errorCode: string | null;
  readonly revision: number;
}

export interface ExportReceipt {
  readonly job: ExportJob;
  readonly deadline: number;
}

function isFormat(value: unknown): value is ExportFormat {
  return value === "json" || value === "pdf";
}

function isOptions(value: unknown): value is ExportOptions {
  if (!isObject(value)) return false;
  const options: Partial<Record<keyof ExportOptions, unknown>> = value;
  return (
    isUuid(options.childId) &&
    isUuid(options.reportVersionId) &&
    isList(options.formats, isFormat) &&
    unique(options.formats) &&
    (options.errorCode === null || typeof options.errorCode === "string")
  );
}

function isJob(value: unknown): value is ExportJob {
  if (!isObject(value)) return false;
  const job: Partial<Record<keyof ExportJob, unknown>> = value;
  const filter = job.filterSnapshot;
  return (
    isUuid(job.exportId) &&
    isUuid(job.requesterId) &&
    isUuid(job.childId) &&
    job.resourceType === "report_versions" &&
    isObject(filter) &&
    onlyKeys(filter, ["reportVersionId"]) &&
    "reportVersionId" in filter &&
    isUuid(filter.reportVersionId) &&
    isFormat(job.format) &&
    typeof job.purpose === "string" &&
    statuses.some((status) => status === job.status) &&
    isTimestamp(job.expiresAt) &&
    (job.status === "completed"
      ? isUuid(job.fileRef) && job.errorCode === null
      : job.fileRef === null) &&
    (job.errorCode === null || typeof job.errorCode === "string") &&
    isPositiveInteger(job.revision)
  );
}

function jobPath(exportId: string): string {
  return `/exports/${encodeURIComponent(exportId)}`;
}

function matchesScope(job: ExportJob, scope: ExportScope): boolean {
  return (
    sameId(job.childId, scope.childId) &&
    sameId(job.requesterId, scope.requesterId) &&
    sameId(job.filterSnapshot.reportVersionId, scope.reportVersionId)
  );
}

function invalidResult(): PlanError {
  return new PlanError("收到的导出结果与当前儿童、报告版本或申请范围不一致。");
}

type ExportMeta = Awaited<ReturnType<typeof reportRequest>>["meta"];

function exportReceipt(data: ExportJob, meta: ExportMeta, started: number): ExportReceipt {
  if (
    !isTimestamp(meta.serverTime) ||
    meta.hasMore ||
    (meta.revision != null && meta.revision !== data.revision)
  )
    throw invalidResult();
  return {
    job: data,
    deadline: started + (Date.parse(data.expiresAt) - Date.parse(meta.serverTime)),
  };
}

export async function readExportOptions(scope: ExportScope, signal: AbortSignal) {
  const path = `/report-versions/${encodeURIComponent(scope.reportVersionId)}/export-options`;
  const { data, meta } = await reportRequest(path, { orgId: scope.orgId, signal });
  if (
    !isOptions(data) ||
    meta.hasMore ||
    !sameId(data.childId, scope.childId) ||
    !sameId(data.reportVersionId, scope.reportVersionId)
  )
    throw invalidResult();
  return data;
}

export async function createReportExport(
  scope: ExportScope,
  operation: ExportOperation,
  csrf: string,
  signal: AbortSignal,
): Promise<ExportReceipt> {
  const started = performance.now();
  const { data, meta } = await reportRequest(
    "/exports",
    { orgId: scope.orgId, signal },
    {
      method: "POST",
      headers: writeHeaders(operation.key, csrf),
      body: JSON.stringify({
        resourceType: "report_versions",
        childId: scope.childId,
        filters: { reportVersionId: scope.reportVersionId },
        format: operation.format,
        purpose: operation.purpose,
      }),
    },
    202,
  );
  if (
    !isJob(data) ||
    !matchesScope(data, scope) ||
    data.format !== operation.format ||
    data.purpose !== operation.purpose ||
    (meta.operationId != null &&
      (!isUuid(meta.operationId) || !sameId(meta.operationId, operation.key)))
  )
    throw invalidResult();
  return exportReceipt(data, meta, started);
}

export async function readReportExport(
  scope: ExportScope,
  previous: ExportReceipt,
  signal: AbortSignal,
): Promise<ExportReceipt> {
  const started = performance.now();
  const { exportId, revision } = previous.job;
  const { data, meta } = await reportRequest(jobPath(exportId), { orgId: scope.orgId, signal });
  if (
    !isJob(data) ||
    !matchesScope(data, scope) ||
    data.format !== previous.job.format ||
    data.purpose !== previous.job.purpose ||
    !sameId(data.exportId, exportId) ||
    data.revision < revision
  )
    throw invalidResult();
  return exportReceipt(data, meta, started);
}

export async function fetchReportExport(
  scope: ExportScope,
  receipt: ExportReceipt,
  signal: AbortSignal,
): Promise<Blob> {
  const { job, deadline } = receipt;
  if (deadline <= performance.now()) throw new PlanError("导出文件已过期。", 410);
  if (job.status !== "completed" || !job.fileRef || !matchesScope(job, scope))
    throw invalidResult();
  const mime = mimeTypes[job.format];
  const combined = AbortSignal.any([signal, AbortSignal.timeout(15_000)]);
  const headers = new Headers({ Accept: mime });
  if (scope.orgId) headers.set("X-Organization-ID", scope.orgId);
  const response = await browserRequest(
    `/api/v1${jobPath(job.exportId)}/download`,
    combined,
    headers,
  );
  if (!response.ok) {
    const value: unknown = await response.json().catch(() => null);
    const error = isErrorResponse(value) ? value.error : null;
    throw new PlanError(error?.message ?? "暂时无法下载报告文件。", response.status, error?.code);
  }
  const received = response.headers.get("Content-Type")?.split(";", 1)[0]?.trim().toLowerCase();
  if (response.status !== 200 || received !== mime) {
    void response.body?.cancel().catch(() => {});
    throw new PlanError("收到的文件格式与所选格式不一致，请重新核对导出进度。");
  }
  const file = await response.blob();
  combined.throwIfAborted();
  if (deadline <= performance.now()) throw new PlanError("导出文件已过期。", 410);
  if (!file.size) throw new PlanError("下载的报告文件为空，请重新核对导出进度。");
  return file;
}
