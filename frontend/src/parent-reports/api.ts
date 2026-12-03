import { restoreSession, AccountError } from "../account/api.ts";
import { isErrorResponse } from "../account/contracts.ts";
import { writeHeaders } from "../grants/api/input.ts";
import {
  isCursor,
  isList,
  isPositiveInteger,
  isText,
  isTimestamp,
  isUuid,
  sameId,
  uniqueIds,
} from "../grants/api/primitives.ts";
import { sameScope, type GuardianSession } from "../parent-overview/access.ts";
import { isCalendarDay } from "../parent-trends/dates.ts";
import { object } from "../plans/contracts.ts";
import { sessionLifetime } from "../recognition-profile/access.ts";
import {
  inPeriod,
  normalizeObservation,
  textLimit,
  type FamilyObservation,
  type ObservationPage,
  type ObservationWrite,
  type Week,
} from "./contracts.ts";

export class ObservationError extends Error {
  constructor(
    readonly status = 0,
    readonly code = "",
    readonly currentRevision: number | null = null,
    readonly fields: readonly string[] = [],
  ) {
    super("家庭观察请求未完成。");
  }
}

function readError(status: number, value: unknown): ObservationError {
  if (!isErrorResponse(value)) return new ObservationError(status);
  const { error } = value;
  const revision = "currentRevision" in error ? error.currentRevision : null;
  return new ObservationError(
    status,
    error.code,
    isPositiveInteger(revision) ? revision : null,
    error.fieldErrors.map(({ field }) => field),
  );
}

function isObservation(value: unknown): value is FamilyObservation {
  if (!object(value)) return false;
  const record: Partial<Readonly<Record<keyof FamilyObservation, unknown>>> = value;
  if (
    !isUuid(record.observationId) ||
    !isUuid(record.childId) ||
    !isUuid(record.authorId) ||
    !isPositiveInteger(record.revision) ||
    !isCalendarDay(record.date) ||
    typeof record.text !== "string" ||
    record.text !== normalizeObservation(record.text)
  ) {
    return false;
  }
  const length = [...record.text].length;
  return length >= 1 && length <= textLimit;
}

function observationPath(childId: string, observationId?: string): string {
  const path = `/api/v1/children/${encodeURIComponent(childId)}/observations`;
  return observationId ? `${path}/${encodeURIComponent(observationId)}` : path;
}

async function reply(path: string, status: number, signal: AbortSignal, init: RequestInit = {}) {
  const bounded = AbortSignal.any([signal, AbortSignal.timeout(15_000)]);
  try {
    const response = await fetch(path, {
      headers: { Accept: "application/json" },
      ...init,
      signal: bounded,
      mode: "same-origin",
      credentials: "same-origin",
      cache: "no-store",
      redirect: "error",
    });
    if ([401, 403, 404, 410].includes(response.status)) {
      void response.body?.cancel().catch(() => {});
      bounded.throwIfAborted();
      throw new ObservationError(response.status);
    }
    const value: unknown = await response.json().catch(() => null);
    bounded.throwIfAborted();
    if (!response.ok) throw readError(response.status, value);
    if (
      response.status !== status ||
      !object(value) ||
      !object(value.meta) ||
      !isText(value.meta.requestId) ||
      !isTimestamp(value.meta.serverTime)
    ) {
      throw new ObservationError();
    }
    return { data: value.data, meta: value.meta };
  } catch (error) {
    if (error instanceof ObservationError) throw error;
    throw new ObservationError();
  }
}

export async function listObservations(
  childId: string,
  week: Week,
  cursor: string | null,
  signal: AbortSignal,
): Promise<ObservationPage> {
  const query = new URLSearchParams({ week, limit: "20" });
  if (cursor) query.set("cursor", cursor);
  const { data, meta } = await reply(`${observationPath(childId)}?${query}`, 200, signal);
  const { nextCursor, hasMore, today, timezone, period } = meta;
  if (
    !isList(data, isObservation) ||
    !uniqueIds(data.map(({ observationId }) => observationId)) ||
    !isCalendarDay(today) ||
    !isText(timezone) ||
    !object(period) ||
    !isCalendarDay(period.start) ||
    !isCalendarDay(period.end) ||
    period.start > period.end ||
    period.timezone !== timezone
  ) {
    throw new ObservationError();
  }
  const dates = { start: period.start, end: period.end, timezone };
  if (
    data.some(
      (record) =>
        !sameId(record.childId, childId) || record.date > today || !inPeriod(record.date, dates),
    ) ||
    !(
      (hasMore === false && nextCursor === null) ||
      (hasMore === true && isCursor(nextCursor) && nextCursor !== cursor && data.length > 0)
    )
  ) {
    throw new ObservationError();
  }
  return { records: data, today, period: dates, nextCursor };
}

export async function readObservation(
  childId: string,
  observationId: string,
  signal: AbortSignal,
): Promise<FamilyObservation> {
  const { data, meta } = await reply(observationPath(childId, observationId), 200, signal);
  if (
    !isObservation(data) ||
    !sameId(data.childId, childId) ||
    !sameId(data.observationId, observationId) ||
    meta.revision !== data.revision
  ) {
    throw new ObservationError();
  }
  return data;
}

export async function writeObservation(
  childId: string,
  operation: ObservationWrite,
  csrf: string,
  signal: AbortSignal,
): Promise<FamilyObservation> {
  const { input, key, target } = operation;
  const body = target ? { ...input, expectedRevision: target.expectedRevision } : input;
  const { data, meta } = await reply(
    observationPath(childId, target?.observationId),
    target ? 200 : 201,
    signal,
    {
      method: target ? "PATCH" : "POST",
      headers: writeHeaders(key, csrf),
      body: JSON.stringify(body),
    },
  );
  if (
    !isObservation(data) ||
    !sameId(data.childId, childId) ||
    data.date !== input.date ||
    data.text !== input.text ||
    meta.revision !== data.revision ||
    !isUuid(meta.operationId) ||
    !sameId(meta.operationId, key) ||
    (target &&
      (!sameId(data.observationId, target.observationId) ||
        data.revision !== target.expectedRevision + 1))
  ) {
    throw new ObservationError();
  }
  return data;
}

export async function observationCsrf(session: GuardianSession, signal: AbortSignal) {
  const started = performance.now();
  const { data, meta } = await restoreSession(
    AbortSignal.any([signal, AbortSignal.timeout(15_000)]),
  );
  signal.throwIfAborted();
  if (
    data.status !== "active" ||
    started + sessionLifetime(meta) <= performance.now() ||
    !sameId(meta.sessionId, session.sessionId) ||
    !sameId(data.userId, session.userId)
  ) {
    throw new AccountError("登录会话已变化，请重新核对账号。", 401);
  }
  if (!data.roles.includes("guardian") || data.roles.includes("child")) {
    throw new AccountError("当前账号没有可用的监护权限。", 403);
  }
  if (
    !sameScope(session, {
      ...session,
      identityProvider: data.identityProvider,
      identitySubject: data.identitySubject,
      verifiedAt: data.verifiedAt,
      childIds: data.guardianChildIds.filter(isUuid).map((id) => id.toLowerCase()),
    })
  ) {
    throw new AccountError("监护权限已变化，请重新读取。", 409);
  }
  return meta.csrfToken;
}
