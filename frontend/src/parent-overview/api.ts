import { isTimestamp, isUuid, sameId } from "../grants/api/primitives.ts";
import { object } from "../plans/contracts.ts";
import {
  isOverview,
  periodFor,
  samePeriod,
  type Overview,
  type Period,
  type Range,
} from "./contracts.ts";

export class OverviewError extends Error {
  constructor(
    readonly status = 0,
    readonly temporary = false,
  ) {
    super("暂时无法读取训练概览。");
  }
}

async function readOverview(
  childId: string,
  signal: AbortSignal,
  period?: Period,
  organizationId?: string,
): Promise<Overview> {
  const query = period ? `?${new URLSearchParams({ ...period })}` : "";
  const request = AbortSignal.any([signal, AbortSignal.timeout(15_000)]);
  const headers = new Headers({ Accept: "application/json" });
  if (organizationId) headers.set("X-Organization-ID", organizationId);
  let response: Response;
  try {
    response = await fetch(`/api/v1/children/${encodeURIComponent(childId)}/overview${query}`, {
      signal: request,
      credentials: "same-origin",
      mode: "same-origin",
      cache: "no-store",
      redirect: "error",
      headers,
    });
    request.throwIfAborted();
  } catch {
    signal.throwIfAborted();
    throw new OverviewError(0, true);
  }
  if (response.status !== 200) {
    const { status } = response;
    throw new OverviewError(status, status === 408 || status === 429 || status >= 500);
  }

  let value: unknown;
  try {
    value = await response.json();
    request.throwIfAborted();
  } catch (error) {
    signal.throwIfAborted();
    throw new OverviewError(0, request.aborted || error instanceof TypeError);
  }
  if (
    !object(value) ||
    !object(value.meta) ||
    !isUuid(value.meta.requestId) ||
    value.meta.requestId !== response.headers.get("X-Request-ID") ||
    !isTimestamp(value.meta.serverTime) ||
    !isOverview(value.data) ||
    !sameId(value.data.childId, childId)
  ) {
    throw new OverviewError();
  }
  const { data } = value;
  if (!samePeriod(data.period, period ?? periodFor(7, data.today, data.period.timezone))) {
    throw new OverviewError();
  }
  return data;
}

export function readOrganizationOverview(
  organizationId: string,
  childId: string,
  signal: AbortSignal,
): Promise<Overview> {
  return readOverview(childId, signal, undefined, organizationId);
}

async function readRelativePeriod(
  childId: string,
  range: Range,
  reference: Overview,
  signal: AbortSignal,
): Promise<Overview> {
  const period = periodFor(range, reference.today, reference.period.timezone);
  const summary = await readOverview(childId, signal, period);
  if (summary.today === period.end) return summary;

  const updated = periodFor(range, summary.today, summary.period.timezone);
  const current = await readOverview(childId, signal, updated);
  if (current.today !== updated.end) throw new OverviewError();
  return current;
}

export async function readRange(
  childId: string,
  range: Range,
  reference: Overview | undefined,
  signal: AbortSignal,
): Promise<Overview> {
  if (range === 7) return readOverview(childId, signal);
  if (reference && sameId(reference.childId, childId)) {
    try {
      return await readRelativePeriod(childId, range, reference, signal);
    } catch (error) {
      if (!(error instanceof OverviewError) || error.status !== 422) throw error;
    }
  }
  return readRelativePeriod(childId, range, await readOverview(childId, signal), signal);
}
