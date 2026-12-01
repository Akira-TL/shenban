import {
  readConsentContext,
  readConsentPage,
  readConsentPolicy,
  ConsentError,
} from "../../../consents/api.ts";
import type {
  ApiMeta,
  Consent,
  ConsentContext,
  ConsentPolicy,
  ConsentPolicySnapshot,
} from "../../../consents/contracts.ts";
import {
  isText,
  isTimestamp,
  isUuid,
  noLaterThan,
  onlyKeys,
  unique,
} from "../../../member-invitations/primitives.ts";
import type { ConsentBinding } from "./contracts.ts";

export function contract(requestId: string | null = null, write = false): ConsentError {
  return new ConsentError("本次用途的对象、文档、版本或服务时间无法核对，请重新读取。", {
    kind: "contract",
    requestId,
    outcomeUnknown: write,
  });
}

export function metadata(
  meta: ApiMeta,
  revision: number | null,
  operationId: string | null,
  write = false,
): void {
  if (
    !onlyKeys(meta, [
      "requestId",
      "serverTime",
      "revision",
      "operationId",
      "nextCursor",
      "hasMore",
    ]) ||
    !isUuid(meta.requestId) ||
    !isTimestamp(meta.serverTime) ||
    meta.revision !== revision ||
    meta.operationId !== operationId ||
    meta.nextCursor !== null ||
    meta.hasMore !== false
  )
    throw contract(meta.requestId, write);
}

export function matchesConsent(value: Consent, binding: ConsentBinding): boolean {
  return (
    value.childId === binding.scope.childId &&
    value.guardianId === binding.scope.userId &&
    value.purpose === binding.purpose &&
    value.dataOrigin === binding.dataOrigin
  );
}

export function verifyConsent(
  value: Consent,
  binding: ConsentBinding,
  serverTime: string,
  write = false,
): void {
  if (
    !matchesConsent(value, binding) ||
    !isTimestamp(value.updatedAt) ||
    !isTimestamp(value.createdAt) ||
    !isTimestamp(value.grantedAt) ||
    (value.expiresAt !== null && !isTimestamp(value.expiresAt)) ||
    (value.revokedAt !== null &&
      (!isTimestamp(value.revokedAt) || !noLaterThan(value.revokedAt, value.updatedAt))) ||
    !noLaterThan(value.createdAt, value.updatedAt) ||
    !noLaterThan(value.grantedAt, value.updatedAt) ||
    !noLaterThan(value.updatedAt, serverTime)
  )
    throw contract(null, write);
}

export function readablePolicy(policy: ConsentPolicy): boolean {
  return (
    policy.available &&
    isText(policy.policyVersion) &&
    policy.documents.length > 0 &&
    policy.documents.every(
      (document) =>
        isText(document.documentId) &&
        document.title.trim().length > 0 &&
        document.text.trim().length > 0,
    ) &&
    unique(policy.documents.map((document) => document.documentId))
  );
}

export async function context(
  binding: ConsentBinding,
  signal: AbortSignal,
): Promise<ConsentContext> {
  const reply = await readConsentContext(binding.scope.childId, binding.purpose, signal);
  metadata(reply.meta, reply.data.currentRevision, null);
  if (reply.data.dataOrigin !== binding.dataOrigin || reply.data.currentConsent === undefined)
    throw contract(reply.meta.requestId);
  if (reply.data.currentConsent)
    verifyConsent(reply.data.currentConsent, binding, reply.meta.serverTime);
  return reply.data;
}

export async function snapshot(
  binding: ConsentBinding,
  consent: Consent,
  signal: AbortSignal,
): Promise<ConsentPolicySnapshot> {
  const reply = await readConsentPolicy(consent.consentId, signal);
  metadata(reply.meta, null, null);
  if (
    reply.data.childId !== binding.scope.childId ||
    reply.data.consentId !== consent.consentId ||
    reply.data.purpose !== binding.purpose ||
    reply.data.dataOrigin !== binding.dataOrigin ||
    reply.data.policyVersion !== consent.policyVersion ||
    !readablePolicy(reply.data)
  )
    throw contract(reply.meta.requestId);
  return reply.data;
}

export async function sameConsent(
  binding: ConsentBinding,
  consentId: string,
  signal: AbortSignal,
): Promise<Consent | null> {
  const cursors = new Set<string>();
  const ids = new Set<string>();
  let cursor: string | undefined;
  for (;;) {
    const reply = await readConsentPage(
      binding.scope.childId,
      { includeHistory: true, limit: 20, cursor },
      signal,
    );
    if (
      !onlyKeys(reply.meta, [
        "requestId",
        "serverTime",
        "revision",
        "operationId",
        "nextCursor",
        "hasMore",
      ]) ||
      !isUuid(reply.meta.requestId) ||
      !isTimestamp(reply.meta.serverTime) ||
      reply.meta.revision !== null ||
      reply.meta.operationId !== null
    )
      throw contract(reply.meta.requestId);
    for (const consent of reply.data) {
      if (
        consent.childId !== binding.scope.childId ||
        consent.guardianId !== binding.scope.userId ||
        consent.dataOrigin !== binding.dataOrigin ||
        ids.has(consent.consentId)
      )
        throw contract(reply.meta.requestId);
      ids.add(consent.consentId);
      if (consent.consentId === consentId) {
        verifyConsent(consent, binding, reply.meta.serverTime);
        return consent;
      }
    }
    if (!reply.meta.hasMore) return null;
    cursor = reply.meta.nextCursor;
    if (cursors.has(cursor)) throw contract(reply.meta.requestId);
    cursors.add(cursor);
  }
}

export async function currentConsent(
  binding: ConsentBinding,
  signal: AbortSignal,
): Promise<Consent | null> {
  const reply = await readConsentPage(
    binding.scope.childId,
    { includeHistory: false, limit: 20 },
    signal,
  );
  metadata(reply.meta, null, null);
  for (const consent of reply.data)
    verifyConsent(consent, { ...binding, purpose: consent.purpose }, reply.meta.serverTime);
  const selected = reply.data.filter((consent) => consent.purpose === binding.purpose);
  if (selected.length > 1) throw contract(reply.meta.requestId);
  return selected[0] ?? null;
}

export async function revokeInputs(
  binding: ConsentBinding,
  selected: Consent,
  signal: AbortSignal,
) {
  const current = await currentConsent(binding, signal);
  if (
    !current ||
    current.consentId !== selected.consentId ||
    current.revision !== selected.revision
  )
    throw new ConsentError("这项同意已不是当前记录，请关闭后重新读取列表。", { status: 409 });
  try {
    return { current, policy: await snapshot(binding, current, signal), error: null };
  } catch (error: unknown) {
    if (error instanceof ConsentError && error.status === 401) throw error;
    return { current, policy: null, error };
  }
}
