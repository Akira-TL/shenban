import { writeHeaders } from "../grants/api/input.ts";
import { isGrantReadMeta, isGrantWriteMeta } from "../grants/api/metadata.ts";
import { sameId } from "../grants/api/primitives.ts";
import { MemberInvitationError, memberInvitationRequest } from "../member-invitations/http.ts";
import {
  isObject,
  isPositiveInteger,
  isTimestamp,
  isUuid,
} from "../member-invitations/primitives.ts";
import { browserRequest, RecordsError } from "./api.ts";

export interface ExportScope {
  readonly childId: string;
  readonly requesterId: string;
  readonly nickname: string;
}

export interface ExportOperation {
  readonly key: string;
  readonly purpose: string;
}

type ExportStatus = "queued" | "running" | "completed" | "failed" | "expired";

export interface ExportRequest {
  readonly exportId: string;
  readonly requesterId: string;
  readonly childId: string;
  readonly resourceType: "expression_records";
  readonly filterSnapshot: Readonly<Record<string, never>>;
  readonly format: "json";
  readonly purpose: string;
  readonly status: ExportStatus;
  readonly expiresAt: string;
  readonly fileRef: string | null;
  readonly errorCode: string | null;
  readonly revision: number;
}

function isExportRequest(value: unknown): value is ExportRequest {
  if (!isObject(value)) return false;
  const job: Partial<Readonly<Record<keyof ExportRequest, unknown>>> = value;
  return (
    isUuid(job.exportId) &&
    isUuid(job.requesterId) &&
    isUuid(job.childId) &&
    job.resourceType === "expression_records" &&
    isObject(job.filterSnapshot) &&
    Object.keys(job.filterSnapshot).length === 0 &&
    job.format === "json" &&
    typeof job.purpose === "string" &&
    (job.status === "queued" ||
      job.status === "running" ||
      job.status === "completed" ||
      job.status === "failed" ||
      job.status === "expired") &&
    isTimestamp(job.expiresAt) &&
    (job.status === "completed" ? isUuid(job.fileRef) : job.fileRef === null) &&
    (job.errorCode === null || typeof job.errorCode === "string") &&
    isPositiveInteger(job.revision)
  );
}

function owned(job: ExportRequest, scope: ExportScope): boolean {
  return sameId(job.childId, scope.childId) && sameId(job.requesterId, scope.requesterId);
}

function failed(error: unknown, writing: boolean): never {
  if (error instanceof RecordsError) throw error;
  if (error instanceof MemberInvitationError) {
    const uncertain = error.outcomeUnknown;
    const text = uncertain
      ? "导出申请结果尚未确认。请保留相同用途，重试原请求。"
      : (error.details?.message ?? "暂时无法核对导出，请重试。");
    throw new RecordsError(text, error.status, uncertain);
  }
  throw new RecordsError("暂时无法核对导出，请重试。", 0, writing);
}

export async function createExport(
  scope: ExportScope,
  operation: ExportOperation,
  csrf: string,
  signal: AbortSignal,
): Promise<ExportRequest> {
  try {
    const { data, meta } = await memberInvitationRequest(
      "/exports",
      isExportRequest,
      writeHeaders(operation.key, csrf),
      signal,
      {
        resourceType: "expression_records",
        childId: scope.childId,
        filters: {},
        format: "json",
        purpose: operation.purpose,
      },
      { expectedStatus: 202, metaGuard: isGrantWriteMeta },
    );
    if (
      !owned(data, scope) ||
      data.purpose !== operation.purpose ||
      !meta.operationId ||
      !sameId(meta.operationId, operation.key) ||
      meta.revision !== data.revision
    )
      throw new RecordsError("导出申请结果尚未确认。请重试原请求。", 0, true);
    return data;
  } catch (error) {
    return failed(error, true);
  }
}

function jobPath(exportId: string): string {
  return "/exports/" + encodeURIComponent(exportId);
}

export async function readExport(
  scope: ExportScope,
  job: ExportRequest,
  signal: AbortSignal,
): Promise<ExportRequest> {
  try {
    const { data, meta } = await memberInvitationRequest(
      jobPath(job.exportId),
      isExportRequest,
      new Headers(),
      signal,
      undefined,
      { metaGuard: isGrantReadMeta },
    );
    if (
      !owned(data, scope) ||
      !sameId(job.exportId, data.exportId) ||
      job.purpose !== data.purpose ||
      data.revision < job.revision ||
      meta.revision !== data.revision
    )
      throw new RecordsError("返回的导出进度无法核对，请重试。");
    return data;
  } catch (error) {
    return failed(error, false);
  }
}

export async function fetchExportFile(job: ExportRequest, signal: AbortSignal): Promise<Blob> {
  const combined = AbortSignal.any([signal, AbortSignal.timeout(15_000)]);
  const response = await browserRequest(
    "/api/v1" + jobPath(job.exportId) + "/download",
    combined,
    new Headers({ Accept: "application/json" }),
  );
  const mime = response.headers.get("Content-Type")?.split(";", 1)[0]?.trim().toLowerCase();
  const disposition = response.headers.get("Content-Disposition")?.split(";", 1)[0]?.trim();
  if (response.status !== 200 || mime !== "application/json" || disposition !== "attachment") {
    void response.body?.cancel().catch(() => {});
    throw new RecordsError(
      response.status === 410 ? "导出文件已过期。请查看进度。" : "暂时无法下载，请查看进度。",
      response.status,
    );
  }
  const file = await response.blob();
  combined.throwIfAborted();
  if (!file.size) throw new RecordsError("收到的导出文件为空，请查看进度。");
  return file;
}
