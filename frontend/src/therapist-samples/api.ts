import { isObject, isPositiveInteger, isUuid, sameId } from "../grants/api/primitives.ts";
import type { AvailableMedia, Detail, Operation, Sample, SampleSummary } from "./contracts.ts";
import { isAnnotation, isDetail, isSummary } from "./contracts.ts";

export interface Scope {
  readonly orgId: string;
  readonly childId: string;
}

export class SampleError extends Error {
  constructor(
    message: string,
    readonly status = 0,
    readonly code = "",
  ) {
    super(message);
  }
}

function unreadable() {
  return new SampleError("样本服务返回的数据暂时无法核对。");
}

async function rejected(response: Response): Promise<SampleError> {
  const data: unknown = await response.json().catch(() => null);
  if (isObject(data) && isObject(data.error) && typeof data.error.message === "string") {
    return new SampleError(
      data.error.message,
      response.status,
      typeof data.error.code === "string" ? data.error.code : "",
    );
  }
  return new SampleError("样本服务暂不可用，请稍后重试。", response.status);
}

async function exchange(
  path: string,
  orgId: string,
  signal: AbortSignal,
  write?: { readonly operation: Operation; readonly csrfToken: string },
): Promise<{ readonly data: unknown; readonly meta: { readonly nextCursor?: unknown } }> {
  const headers = new Headers({ Accept: "application/json", "X-Organization-ID": orgId });
  if (write) {
    headers.set("Content-Type", "application/json");
    headers.set("X-CSRF-Token", write.csrfToken);
    headers.set("Idempotency-Key", write.operation.id);
  }
  const response = await fetch(path, {
    headers,
    method: write ? "POST" : "GET",
    body: write ? JSON.stringify(write.operation.body) : undefined,
    credentials: "same-origin",
    mode: "same-origin",
    redirect: "error",
    cache: "no-store",
    signal: AbortSignal.any([signal, AbortSignal.timeout(15_000)]),
  });
  if (!response.ok) throw await rejected(response);
  const result: unknown = await response.json();
  signal.throwIfAborted();
  if (!isObject(result) || !isObject(result.meta)) throw unreadable();
  return { data: result.data, meta: { nextCursor: result.meta.nextCursor } };
}

export async function listSamples(
  scope: Scope,
  filters: { readonly submitted: boolean; readonly assessmentId: string | null },
  cursor: string | null,
  signal: AbortSignal,
): Promise<{ readonly items: readonly SampleSummary[]; readonly nextCursor: string | null }> {
  const query = new URLSearchParams();
  if (filters.submitted) query.set("status", "submitted");
  if (filters.assessmentId) query.set("assessmentId", filters.assessmentId);
  if (cursor) query.set("cursor", cursor);
  const path = `/api/v1/children/${scope.childId}/samples?${query}`;
  const { data, meta } = await exchange(path, scope.orgId, signal);
  if (
    !Array.isArray(data) ||
    !data.every(isSummary) ||
    !data.every(
      (item: SampleSummary) =>
        sameId(scope.childId, item.childId) &&
        (!filters.assessmentId ||
          (item.assessmentId && sameId(item.assessmentId, filters.assessmentId))),
    )
  )
    throw unreadable();
  const nextCursor =
    typeof meta.nextCursor === "string" && meta.nextCursor.length <= 100 ? meta.nextCursor : null;
  return { items: data, nextCursor };
}

export async function readSample(
  orgId: string,
  sampleId: string,
  signal: AbortSignal,
): Promise<Detail> {
  const { data } = await exchange(`/api/v1/samples/${sampleId}`, orgId, signal);
  if (!isDetail(data) || !sameId(data.orgId, orgId) || !sameId(data.sample.sampleId, sampleId))
    throw unreadable();
  return data;
}

export async function writeAnnotation(
  scope: Scope,
  sampleId: string,
  operation: Operation,
  csrfToken: string,
  signal: AbortSignal,
) {
  const path =
    operation.kind === "save"
      ? `/api/v1/samples/${operation.sampleId}/annotations`
      : `/api/v1/annotations/${operation.annotationId}/review`;
  const { data } = await exchange(path, scope.orgId, signal, { operation, csrfToken });
  if (
    !isAnnotation(data) ||
    !sameId(data.orgId, scope.orgId) ||
    !sameId(data.childId, scope.childId) ||
    !sameId(data.sampleId, sampleId) ||
    (operation.kind === "review" &&
      (!sameId(data.annotationId, operation.annotationId) ||
        data.revision !== operation.body.revision))
  )
    throw unreadable();
  return data;
}

export async function checkMetadata(
  scope: Scope,
  sample: Sample,
  media: AvailableMedia,
  signal: AbortSignal,
): Promise<void> {
  const { data } = await exchange(media.metadataPath, scope.orgId, signal);
  if (
    !isObject(data) ||
    !isUuid(data.recordingId) ||
    !isUuid(data.childId) ||
    !sameId(data.recordingId, sample.recordingId) ||
    !sameId(data.childId, scope.childId) ||
    data.purpose !== sample.purpose ||
    data.durationMs !== media.durationMs ||
    data.status !== "ready"
  ) {
    throw unreadable();
  }
}

export async function mediaBytes(
  scope: Scope,
  media: AvailableMedia,
  limit: number,
  signal: AbortSignal,
  check = false,
): Promise<ArrayBuffer> {
  const headers = new Headers({ Accept: "audio/wav", "X-Organization-ID": scope.orgId });
  if (check) headers.set("Range", "bytes=0-0");
  const response = await fetch(media.mediaPath, {
    headers,
    credentials: "same-origin",
    mode: "same-origin",
    redirect: "error",
    cache: "no-store",
    signal: AbortSignal.any([signal, AbortSignal.timeout(check ? 3_000 : 15_000)]),
  });
  if (!response.ok) throw await rejected(response);
  const length = Number(response.headers.get("Content-Length"));
  const valid = check
    ? length === 1 && /^bytes 0-0\/\d+$/.test(response.headers.get("Content-Range") ?? "")
    : isPositiveInteger(length) && length > 44 && length <= limit;
  if (
    response.status !== (check ? 206 : 200) ||
    response.headers.get("Content-Type") !== "audio/wav" ||
    !valid
  ) {
    void response.body?.cancel().catch(() => {});
    throw new SampleError("原音读取返回了无法核对的格式。");
  }
  const bytes = await response.arrayBuffer();
  signal.throwIfAborted();
  if (bytes.byteLength !== length) throw new SampleError("原音读取中断，请重试。");
  return bytes;
}
