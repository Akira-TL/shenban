import { createConsent, revokeConsent, ConsentError } from "../../../consents/api.ts";
import type { Consent, CreateConsentBody } from "../../../consents/contracts.ts";
import { isUuid } from "../../../member-invitations/primitives.ts";
import type { ConsentBinding, ConsentPending } from "./contracts.ts";
import { contract, currentConsent, metadata, verifyConsent } from "./requests.ts";

interface ConfirmedWrite {
  readonly message: string;
  readonly serverTime: string;
  readonly consentId?: string;
  readonly impactJobId?: string;
}

export async function sendConsent(
  binding: ConsentBinding,
  pending: ConsentPending,
  payload: CreateConsentBody | null,
  reason: string,
  consent: Consent | null,
  csrf: string,
  signal: AbortSignal,
): Promise<ConfirmedWrite> {
  if (payload) {
    const reply = await createConsent(
      binding.scope.childId,
      payload,
      pending.operationId,
      csrf,
      signal,
    );
    metadata(reply.meta, reply.data.revision, pending.operationId, true);
    verifyConsent(reply.data, binding, reply.meta.serverTime, true);
    if (
      reply.data.evidenceRef !== payload.evidenceRef ||
      reply.data.policyVersion !== payload.policyVersion
    )
      throw contract(reply.meta.requestId, true);
    return {
      message: "原同意操作已确认，当前用途状态已重新读取。",
      serverTime: reply.meta.serverTime,
      consentId: reply.data.consentId,
    };
  }
  if (!consent) throw contract();
  const current = await currentConsent(binding, signal);
  if (
    !current ||
    current.consentId !== consent.consentId ||
    current.revision !== consent.revision ||
    current.revokedAt !== null
  )
    throw new ConsentError("待撤回记录已不再是当前有效同意，请重新读取。", { status: 409 });
  const reply = await revokeConsent(
    consent.consentId,
    reason,
    consent.revision,
    pending.operationId,
    csrf,
    signal,
  );
  metadata(reply.meta, reply.data.revision, null, true);
  verifyConsent(reply.data, binding, reply.meta.serverTime, true);
  if (
    !reply.data.revokedAt ||
    !isUuid(reply.data.impactJobId) ||
    reply.data.consentId !== consent.consentId
  )
    throw contract(reply.meta.requestId, true);
  return {
    message: "用途已撤回；后续处置任务已登记，进度未知，尚不能确认数据处置完成。",
    serverTime: reply.meta.serverTime,
    impactJobId: reply.data.impactJobId,
  };
}
