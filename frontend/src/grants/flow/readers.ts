import { AccountError, restoreSession } from "../../account/api.ts";
import type { IdentityResponse } from "../../account/contracts.ts";
import { readChild } from "../../children/api.ts";
import type { Child } from "../../children/contracts.ts";
import { readConsentPage } from "../../consents/api.ts";
import type { Consent, ConsentPageResponse } from "../../consents/contracts.ts";
import { readGrantManagementContext, readGrantPage } from "../api/index.ts";
import type { GrantPageReply } from "../api/index.ts";
import { failureStatus } from "./state.ts";
import { GrantError } from "../api/index.ts";

export type ManagementFacts = Awaited<ReturnType<typeof readGrantManagementContext>>["data"];

export async function verifyFamilyIdentity(
  previous: IdentityResponse,
  childId: string,
  facts: ManagementFacts,
  signal: AbortSignal,
): Promise<IdentityResponse> {
  const bounded = AbortSignal.any([signal, AbortSignal.timeout(15000)]);
  const results = await Promise.allSettled([
    restoreSession(bounded),
    readGrantManagementContext(childId, previous.data.userId, bounded),
  ]);
  const [identity, context] = results;
  if (identity.status === "rejected") throw identity.reason;
  if (context.status === "rejected") throw context.reason;
  const current = identity.value;
  const latest = context.value.data;
  if (
    current.meta.sessionId !== previous.meta.sessionId ||
    current.data.userId !== previous.data.userId ||
    current.data.identityProvider !== previous.data.identityProvider ||
    current.data.identitySubject !== previous.data.identitySubject ||
    !current.data.roles.includes("guardian") ||
    !current.data.guardianChildIds.includes(childId) ||
    latest.relationshipId !== facts.relationshipId ||
    latest.relationshipRevision !== facts.relationshipRevision ||
    latest.timezone !== facts.timezone ||
    latest.dataOrigin !== facts.dataOrigin
  )
    throw new AccountError("账号、家庭资料或监护关系已变化，请重新读取。", 403);
  return current;
}

export interface FamilySlice {
  readonly child: Child;
  readonly management: ManagementFacts;
  readonly currentConsents: readonly Consent[];
  readonly currentConsentError: unknown;
  readonly consentPage: ConsentPageResponse | null;
  readonly grantPage: GrantPageReply | null;
  readonly consentError: unknown;
  readonly grantError: unknown;
  readonly serverTimes: readonly string[];
}

export async function readFamilySlice(
  session: IdentityResponse,
  childId: string,
  signal: AbortSignal,
): Promise<FamilySlice> {
  const actorId = session.data.userId;
  const results = await Promise.allSettled([
    readChild(childId, signal),
    readGrantManagementContext(childId, actorId, signal),
    readConsentPage(childId, { includeHistory: false, limit: 20 }, signal),
    readConsentPage(childId, { includeHistory: true, limit: 20 }, signal),
    readGrantPage({ childId, expectedGuardianId: actorId, signal }),
  ]);
  const [child, management, current, consents, grants] = results;
  for (const result of results) {
    if (
      result.status === "rejected" &&
      (failureStatus(result.reason) === 401 ||
        (result.reason instanceof GrantError && result.reason.kind === "contract"))
    )
      throw result.reason;
  }
  if (child.status === "rejected") throw child.reason;
  if (management.status === "rejected") throw management.reason;
  if (
    management.value.data.dataOrigin !== child.value.data.dataOrigin ||
    (current.status === "fulfilled" &&
      (current.value.meta.hasMore ||
        current.value.data.some(
          (item) =>
            item.childId !== childId ||
            item.guardianId !== actorId ||
            item.dataOrigin !== child.value.data.dataOrigin,
        ))) ||
    (consents.status === "fulfilled" &&
      consents.value.data.some(
        (item) =>
          item.childId !== childId ||
          item.guardianId !== actorId ||
          item.dataOrigin !== child.value.data.dataOrigin,
      ))
  )
    throw new Error("当前儿童、监护关系或用途同意不一致，请重新读取。");
  const times = [child.value.meta.serverTime, management.value.meta.serverTime];
  if (current.status === "fulfilled") times.push(current.value.meta.serverTime);
  if (consents.status === "fulfilled") times.push(consents.value.meta.serverTime);
  if (grants.status === "fulfilled") times.push(grants.value.meta.serverTime);
  return {
    child: child.value.data,
    management: management.value.data,
    currentConsents: current.status === "fulfilled" ? current.value.data : [],
    currentConsentError: current.status === "rejected" ? current.reason : null,
    consentPage: consents.status === "fulfilled" ? consents.value : null,
    grantPage: grants.status === "fulfilled" ? grants.value : null,
    consentError:
      consents.status === "rejected"
        ? consents.reason
        : current.status === "rejected"
          ? current.reason
          : null,
    grantError: grants.status === "rejected" ? grants.reason : null,
    serverTimes: times,
  };
}
