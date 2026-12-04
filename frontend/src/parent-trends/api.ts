import { listConsents } from "../consents/api.ts";
import { isTimestamp, isUuid, sameId } from "../grants/api/primitives.ts";
import { confirmGuardian, type GuardianSession } from "../parent-overview/access.ts";
import { periodFor, samePeriod, type MetricKey } from "../parent-overview/contracts.ts";
import { object } from "../plans/contracts.ts";
import { isTrends, metricKeys, type Trends } from "./contracts.ts";
import { customQuery, relativeQuery, type Range, type TrendQuery } from "./dates.ts";

interface ReportTrendScope {
  readonly orgId: string;
  readonly reportVersionId: string;
  readonly timezone: string;
}

export class TrendsError extends Error {
  constructor(readonly status = 0) {
    super("暂时无法读取成长趋势。");
  }
}

export async function readTrends(
  childId: string,
  signal: AbortSignal,
  query?: TrendQuery,
  keys: readonly MetricKey[] = [],
  scope?: ReportTrendScope,
): Promise<Trends> {
  signal.throwIfAborted();
  if (scope && !query) throw new TrendsError();
  const parameters = new URLSearchParams(query ? { ...query } : undefined);
  for (const key of keys) parameters.append("metricKeys", key);
  const headers = new Headers({ Accept: "application/json" });
  if (scope) {
    parameters.set("reportVersionId", scope.reportVersionId);
    headers.set("X-Organization-ID", scope.orgId);
  }
  const search = parameters.size ? `?${parameters}` : "";
  const request = AbortSignal.any([signal, AbortSignal.timeout(15_000)]);
  const response = await fetch(`/api/v1/children/${encodeURIComponent(childId)}/trends${search}`, {
    signal: request,
    credentials: "same-origin",
    mode: "same-origin",
    redirect: "error",
    cache: "no-store",
    headers,
  });
  request.throwIfAborted();
  if (response.status !== 200) throw new TrendsError(response.status);

  const body: unknown = await response.json();
  request.throwIfAborted();
  if (
    !object(body) ||
    !object(body.meta) ||
    !isUuid(body.meta.requestId) ||
    body.meta.requestId !== response.headers.get("X-Request-ID") ||
    !isTimestamp(body.meta.serverTime) ||
    !isTrends(body.data, keys.length ? keys : metricKeys) ||
    !sameId(childId, body.data.childId)
  )
    throw new TrendsError();

  const { data } = body;
  const expected = query
    ? { ...query, timezone: scope?.timezone ?? data.period.timezone }
    : periodFor(7, data.today, data.period.timezone);
  const sameReport = scope
    ? !!data.reportVersionId && sameId(scope.reportVersionId, data.reportVersionId)
    : data.reportVersionId === undefined;
  if (
    data.granularity !== (query?.granularity ?? "day") ||
    !samePeriod(data.period, expected) ||
    !sameReport
  ) {
    throw new TrendsError();
  }
  return data;
}

async function readRange(childId: string, range: Range, signal: AbortSignal): Promise<Trends> {
  if (range.kind === "custom") return readTrends(childId, signal, customQuery(range));

  const anchor = await readTrends(childId, signal);
  if (range.kind === "7d") return anchor;
  const query = relativeQuery(range.kind, anchor.today, anchor.period.timezone);
  const data = await readTrends(childId, signal, query);
  if (data.today === query.end && data.period.timezone === anchor.period.timezone) return data;

  const updated = relativeQuery(range.kind, data.today, data.period.timezone);
  const current = await readTrends(childId, signal, updated);
  if (current.today !== updated.end || current.period.timezone !== data.period.timezone) {
    throw new TrendsError();
  }
  return current;
}

export async function confirmTrendAccess(
  session: GuardianSession,
  childId: string,
  signal: AbortSignal,
): Promise<GuardianSession> {
  const consentRead = await listConsents(childId, false, signal);
  const current = await confirmGuardian(session, signal);
  const active = consentRead.data.filter((consent) => consent.purpose === "service");
  const consent = active[0];
  if (
    active.length !== 1 ||
    !consent ||
    !sameId(consent.guardianId, current.userId) ||
    consent.revokedAt !== null ||
    Date.parse(consent.grantedAt) > current.serverTime ||
    (consent.expiresAt !== null && Date.parse(consent.expiresAt) <= current.serverTime)
  )
    throw new TrendsError(403);

  return current;
}

export async function readScopedTrends(
  session: GuardianSession,
  childId: string,
  range: Range,
  signal: AbortSignal,
): Promise<{ data: Trends; session: GuardianSession }> {
  if (!session.childIds.includes(childId)) throw new TrendsError(403);
  const data = await readRange(childId, range, signal);
  return { data, session: await confirmTrendAccess(session, childId, signal) };
}
