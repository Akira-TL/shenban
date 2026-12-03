import { AccountError, restoreSession } from "../account/api.ts";
import { ChildrenError } from "../children/api.ts";
import { ConsentError, listConsents } from "../consents/api.ts";
import { GrantError } from "../grants/api/errors.ts";
import { readGrantManagementContext } from "../grants/api/management.ts";
import { isTimestamp, isUuid, sameId, sameSet } from "../grants/api/primitives.ts";
import { sessionLifetime } from "../recognition-profile/access.ts";
import { OverviewError, readRange } from "./api.ts";
import { dayInZone, periodFor, samePeriod, type Overview, type Range } from "./contracts.ts";

export interface GuardianSession {
  readonly userId: string;
  readonly sessionId: string;
  readonly identityProvider: string;
  readonly identitySubject: string;
  readonly verifiedAt: string | null;
  readonly childIds: readonly string[];
  readonly serverTime: number;
  readonly deadline: number;
}

interface OverviewRead {
  readonly data: Overview;
  readonly session: GuardianSession;
  readonly stale: boolean;
}

export async function readGuardian(signal: AbortSignal): Promise<GuardianSession> {
  const started = performance.now();
  const { data, meta } = await restoreSession(
    AbortSignal.any([signal, AbortSignal.timeout(15_000)]),
  );
  signal.throwIfAborted();
  const deadline = started + sessionLifetime(meta);
  if (
    data.status !== "active" ||
    !isUuid(data.userId) ||
    !isUuid(meta.sessionId) ||
    !isTimestamp(meta.sessionExpiresAt) ||
    !isTimestamp(meta.serverTime) ||
    !(deadline > performance.now())
  ) {
    throw new AccountError("当前会话已失效，请重新登录。", 401);
  }
  if (!data.roles.includes("guardian") || data.roles.includes("child")) {
    throw new AccountError("请使用监护人账号查看家长首页。", 403);
  }
  return {
    userId: data.userId.toLowerCase(),
    sessionId: meta.sessionId.toLowerCase(),
    identityProvider: data.identityProvider,
    identitySubject: data.identitySubject,
    verifiedAt: data.verifiedAt,
    childIds: data.guardianChildIds.filter(isUuid).map((id) => id.toLowerCase()),
    serverTime: Date.parse(meta.serverTime),
    deadline,
  };
}

export function sameScope(initial: GuardianSession, current: GuardianSession): boolean {
  return (
    initial.userId === current.userId &&
    initial.sessionId === current.sessionId &&
    initial.identityProvider === current.identityProvider &&
    initial.identitySubject === current.identitySubject &&
    initial.verifiedAt === current.verifiedAt &&
    sameSet(initial.childIds, current.childIds)
  );
}

export async function confirmGuardian(
  session: GuardianSession,
  signal: AbortSignal,
): Promise<GuardianSession> {
  const current = await readGuardian(signal);
  if (sameScope(session, current)) return current;
  if (current.sessionId !== session.sessionId || current.userId !== session.userId) {
    throw new AccountError("登录会话已变化，请重新读取。", 401);
  }
  throw new AccountError("监护权限已变化，请重新读取。", 409);
}

async function verifyStaleAccess(
  childId: string,
  session: GuardianSession,
  signal: AbortSignal,
): Promise<{ session: GuardianSession; timezone: string }> {
  const [context, consents] = await Promise.all([
    readGrantManagementContext(childId, session.userId, signal),
    listConsents(childId, false, signal),
  ]);
  const current = await confirmGuardian(session, signal);
  const active = consents.data.filter((consent) => consent.purpose === "service");
  const consent = active[0];
  const now = current.serverTime;
  if (
    active.length !== 1 ||
    !consent ||
    !sameId(consent.guardianId, current.userId) ||
    consent.dataOrigin !== context.data.dataOrigin ||
    consent.revokedAt !== null ||
    Date.parse(consent.grantedAt) > now ||
    (consent.expiresAt !== null && Date.parse(consent.expiresAt) <= now)
  ) {
    throw new OverviewError(403);
  }
  return { session: current, timezone: context.data.timezone };
}

export async function readScopedOverview(
  session: GuardianSession,
  childId: string,
  range: Range,
  reference: Overview | undefined,
  cached: Overview | undefined,
  signal: AbortSignal,
): Promise<OverviewRead> {
  if (!session.childIds.includes(childId)) throw new OverviewError(403);
  const anchor =
    reference && reference.today === dayInZone(session.serverTime, reference.period.timezone)
      ? reference
      : undefined;
  try {
    const data = await readRange(childId, range, anchor, signal);
    return { data, session: await confirmGuardian(session, signal), stale: false };
  } catch (error) {
    signal.throwIfAborted();
    if (
      !(error instanceof OverviewError) ||
      !error.temporary ||
      !cached ||
      !sameId(cached.childId, childId)
    ) {
      throw error;
    }
    const verified = await verifyStaleAccess(childId, session, signal);
    const today = dayInZone(verified.session.serverTime, verified.timezone);
    if (!samePeriod(cached.period, periodFor(range, today, verified.timezone))) throw error;
    return {
      data: { ...cached, reportStatus: "unavailable", recentReportId: null },
      session: verified.session,
      stale: true,
    };
  }
}

export function errorStatus(error: unknown): number {
  if (
    error instanceof AccountError ||
    error instanceof ChildrenError ||
    error instanceof OverviewError ||
    error instanceof ConsentError ||
    error instanceof GrantError
  )
    return error.status;
  return 0;
}
