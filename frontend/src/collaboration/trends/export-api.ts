import { writeHeaders } from "../../grants/api/input.ts";
import { isPositiveInteger, isTimestamp, isUuid, sameId } from "../../grants/api/primitives.ts";
import { samePeriod } from "../../parent-overview/contracts.ts";
import type { Granularity } from "../../parent-trends/dates.ts";
import { PlanError, request } from "../../plans/api.ts";
import { object } from "../../plans/contracts.ts";
import {
  capabilityKey,
  type CapabilitySeries,
  type CapabilitySummary,
} from "../overview/capabilities.ts";
import { isOrganizationMetrics, type OrganizationMetrics } from "../overview/contracts.ts";

interface ExportFilters {
  readonly orgId: string;
  readonly groupId: string | null;
  readonly start: string;
  readonly end: string;
  readonly granularity: Granularity;
  readonly comparisonStart?: string;
  readonly comparisonEnd?: string;
}

export interface ExportScope {
  readonly current: OrganizationMetrics;
  readonly previous: OrganizationMetrics | null;
}

export interface ExportOperation {
  readonly key: string;
  readonly purpose: string;
}

export interface ExportReceipt {
  readonly exportId: string;
  readonly status: "completed" | "expired";
  readonly deadline: number;
}

function exportFilters({ current, previous }: ExportScope): ExportFilters {
  const { orgId, groupId, period, granularity } = current;
  return {
    orgId,
    groupId,
    start: period.start,
    end: period.end,
    granularity,
    ...(previous && { comparisonStart: previous.period.start, comparisonEnd: previous.period.end }),
  };
}

export function taskDenominator(data: OrganizationMetrics): number | null {
  return (
    data.metrics.find((metric) => metric.key === "trainingCompletionRate")?.denominator ?? null
  );
}

function matchesFilters(value: unknown, filters: ExportFilters): boolean {
  return (
    object(value) &&
    isUuid(value.orgId) &&
    sameId(value.orgId, filters.orgId) &&
    (filters.groupId === null
      ? value.groupId === null
      : isUuid(value.groupId) && sameId(value.groupId, filters.groupId)) &&
    value.start === filters.start &&
    value.end === filters.end &&
    value.granularity === filters.granularity &&
    (value.comparisonStart ?? undefined) === filters.comparisonStart &&
    (value.comparisonEnd ?? undefined) === filters.comparisonEnd
  );
}

export async function createExport(
  scope: ExportScope,
  operation: ExportOperation,
  csrf: string,
  signal: AbortSignal,
): Promise<ExportReceipt> {
  const filters = exportFilters(scope);
  const started = performance.now();
  const { data, meta } = await request(
    "/exports",
    filters.orgId,
    signal,
    {
      method: "POST",
      headers: writeHeaders(operation.key, csrf),
      body: JSON.stringify({
        resourceType: "organization_metrics",
        filters,
        format: "json",
        purpose: operation.purpose,
      }),
    },
    202,
  );
  signal.throwIfAborted();
  if (
    !object(data) ||
    !isUuid(data.exportId) ||
    (data.status !== "completed" && data.status !== "expired") ||
    !isTimestamp(data.expiresAt) ||
    !isTimestamp(meta.serverTime) ||
    !isPositiveInteger(data.revision) ||
    (meta.revision != null && meta.revision !== data.revision) ||
    (meta.operationId != null && meta.operationId !== operation.key) ||
    meta.hasMore ||
    !matchesFilters(data.filterSnapshot, filters)
  )
    throw new PlanError("导出回执与确认的机构、班组或统计周期无法核对。");

  return {
    exportId: data.exportId,
    status: data.status,
    deadline: started + (Date.parse(data.expiresAt) - Date.parse(meta.serverTime)),
  };
}

export async function downloadExport(
  receipt: ExportReceipt,
  scope: ExportScope,
  signal: AbortSignal,
): Promise<Blob> {
  const filters = exportFilters(scope);
  const query = new URLSearchParams({ orgId: filters.orgId });
  const path = `/api/v1/exports/${encodeURIComponent(receipt.exportId)}/download?${query}`;
  const combined = AbortSignal.any([signal, AbortSignal.timeout(15_000)]);
  const response = await fetch(path, {
    headers: { Accept: "application/json" },
    credentials: "same-origin",
    mode: "same-origin",
    cache: "no-store",
    redirect: "error",
    signal: combined,
  });
  combined.throwIfAborted();
  const mediaType = response.headers.get("Content-Type")?.split(";", 1)[0]?.trim().toLowerCase();
  const disposition = response.headers.get("Content-Disposition");
  if (
    response.status !== 200 ||
    mediaType !== "application/json" ||
    !/^attachment(?:;|$)/i.test(disposition ?? "")
  ) {
    void response.body?.cancel().catch(() => {});
    throw new PlanError("未收到可下载的群组汇总文件。", response.ok ? 0 : response.status);
  }
  const file = await response.blob();
  let payload: unknown;
  try {
    payload = JSON.parse(await file.text());
  } catch {
    throw new PlanError("无法读取群组汇总文件。");
  }
  combined.throwIfAborted();
  if (
    !object(payload) ||
    payload.version !== 1 ||
    !isTimestamp(payload.generatedAt) ||
    !matchesFilters(payload.filterSnapshot, filters)
  )
    throw new PlanError("无法核对群组汇总文件的版本或统计范围。");

  verifySummary(payload.current, scope.current);
  if (scope.previous) verifySummary(payload.comparison, scope.previous);
  else if (payload.comparison !== null) throw new PlanError("汇总文件包含未经确认的对照周期。");
  return file;
}

function sameScores(left: CapabilitySummary, right: CapabilitySummary): boolean {
  return (
    left.value === right.value &&
    left.sampleCount === right.sampleCount &&
    left.reportCount === right.reportCount &&
    left.childCount === right.childCount
  );
}

function sameCapabilities(
  actual: readonly CapabilitySeries[] = [],
  confirmed: readonly CapabilitySeries[] = [],
): boolean {
  if (actual.length !== confirmed.length) return false;
  const expected = new Map(confirmed.map((series) => [capabilityKey(series), series]));
  return actual.every((series) => {
    const match = expected.get(capabilityKey(series));
    return (
      !!match &&
      series.scaleTitle === match.scaleTitle &&
      sameScores(series.summary, match.summary) &&
      series.points.length === match.points.length &&
      series.points.every((point, index) => {
        const original = match.points[index];
        return (
          !!original &&
          point.start === original.start &&
          point.end === original.end &&
          sameScores(point, original)
        );
      })
    );
  });
}

function verifySummary(value: unknown, expected: OrganizationMetrics): void {
  if (
    !isOrganizationMetrics(value) ||
    !sameId(value.orgId, expected.orgId) ||
    value.groupId !== expected.groupId ||
    value.childId != null ||
    value.granularity !== expected.granularity ||
    !samePeriod(value.period, expected.period)
  )
    throw new PlanError("无法核对群组汇总文件的机构、班组或周期。");
  if (
    taskDenominator(value) !== taskDenominator(expected) ||
    value.authorizedChildCount !== expected.authorizedChildCount ||
    !sameCapabilities(value.capabilitySeries, expected.capabilitySeries)
  )
    throw new PlanError("统计数据已有变化，请重新核对导出范围、任务分母和能力统计。", 409);
}
