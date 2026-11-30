import type {
  ApiResponse,
  Consent,
  ConsentContext,
  ConsentOperation,
  ConsentPolicySnapshot,
  ConsentPurpose,
  CreatedConsentResponse,
  CreateConsentBody,
  RevokedConsent,
} from "./contracts.ts";
import {
  isConsent,
  isConsentContext,
  isConsentList,
  isConsentOperation,
  isConsentPolicySnapshot,
  isConsentPurpose,
  isCreatedConsentResponse,
  isCreateConsentBody,
  isIdentifier,
  isRevokedConsent,
  isText,
} from "./guards.ts";
import { ConsentError, consentRequest, invalidConsentResponse } from "./http.ts";

export { ConsentError } from "./http.ts";

function identifier(value: string): string {
  if (!isIdentifier(value))
    throw new ConsentError("请提供完整的儿童、同意或操作标识。", { kind: "input" });
  return encodeURIComponent(value);
}

function writeHeaders(key: string, csrf: string): HeadersInit {
  if (
    !isText(key) ||
    !isText(csrf) ||
    [...key].length > 128 ||
    key !== key.trim() ||
    csrf !== csrf.trim() ||
    /[\u0000-\u001f\u007f]/.test(key + csrf)
  ) {
    throw new ConsentError("缺少有效的原提交标识或会话验证信息，请重新读取账号。", {
      kind: "input",
    });
  }
  try {
    return new Headers({
      "Content-Type": "application/json",
      "Idempotency-Key": key,
      "X-CSRF-Token": csrf,
    });
  } catch {
    throw new ConsentError("提交标识或会话验证信息无法发送，请核对原操作并重新读取账号。", {
      kind: "input",
    });
  }
}

export async function readConsentContext(
  childId: string,
  purpose: ConsentPurpose,
  signal?: AbortSignal,
): Promise<ApiResponse<ConsentContext>> {
  if (!isConsentPurpose(purpose))
    throw new ConsentError("请指定有效的同意用途。", { kind: "input" });
  const query = new URLSearchParams({ purpose });
  const reply = await consentRequest(
    `/children/${identifier(childId)}/consents/context?${query}`,
    isConsentContext,
    signal,
  );
  const current = reply.data.currentConsent;
  if (
    reply.data.childId !== childId ||
    reply.data.purpose !== purpose ||
    (reply.meta.revision != null && reply.meta.revision !== reply.data.currentRevision) ||
    (current != null &&
      (current.childId !== childId ||
        current.purpose !== purpose ||
        current.dataOrigin !== reply.data.dataOrigin))
  )
    throw invalidConsentResponse(reply);
  return reply;
}

export async function createConsent(
  childId: string,
  body: CreateConsentBody,
  key: string,
  csrf: string,
  signal?: AbortSignal,
): Promise<CreatedConsentResponse> {
  if (!isCreateConsentBody(body))
    throw new ConsentError("用途同意的版本、验证引用或期限不完整。", { kind: "input" });
  const submitted: CreateConsentBody = {
    purpose: body.purpose,
    policyVersion: body.policyVersion,
    evidenceRef: body.evidenceRef,
    expiresAt: body.expiresAt ?? null,
  };
  const reply = await consentRequest(
    `/children/${identifier(childId)}/consents`,
    isConsent,
    signal,
    {
      method: "POST",
      headers: writeHeaders(key, csrf),
      body: JSON.stringify(submitted),
    },
    201,
  );
  const consent = reply.data;
  const expiresMatch =
    submitted.expiresAt == null
      ? consent.expiresAt === null
      : consent.expiresAt !== null &&
        Date.parse(consent.expiresAt) === Date.parse(submitted.expiresAt);
  if (
    !isCreatedConsentResponse(reply) ||
    consent.childId !== childId ||
    consent.purpose !== submitted.purpose ||
    consent.policyVersion !== submitted.policyVersion ||
    consent.evidenceRef !== submitted.evidenceRef ||
    consent.revokedAt !== null ||
    !expiresMatch
  )
    throw invalidConsentResponse(reply, true);
  return reply;
}

export async function readConsentOperation(
  operationId: string,
  childId: string,
  signal?: AbortSignal,
): Promise<ApiResponse<ConsentOperation>> {
  identifier(childId);
  const query = new URLSearchParams({ childId });
  const reply = await consentRequest(
    `/consent-operations/${identifier(operationId)}?${query}`,
    isConsentOperation,
    signal,
  );
  if (reply.data.operationId !== operationId || reply.data.childId !== childId)
    throw invalidConsentResponse(reply);
  return reply;
}

export async function readConsentPolicy(
  consentId: string,
  signal?: AbortSignal,
): Promise<ApiResponse<ConsentPolicySnapshot>> {
  const reply = await consentRequest(
    `/consents/${identifier(consentId)}/policy`,
    isConsentPolicySnapshot,
    signal,
  );
  if (reply.data.consentId !== consentId) throw invalidConsentResponse(reply);
  return reply;
}

export async function revokeConsent(
  consentId: string,
  reason: string,
  expectedRevision: number,
  key: string,
  csrf: string,
  signal?: AbortSignal,
): Promise<ApiResponse<RevokedConsent>> {
  if (
    !Number.isSafeInteger(expectedRevision) ||
    expectedRevision < 1 ||
    !isText(reason) ||
    [...reason.trim().normalize("NFC")].length > 2000
  ) {
    throw new ConsentError("请核对当前同意版本，并填写1至2000字的撤回理由。", { kind: "input" });
  }
  const reply = await consentRequest(
    `/consents/${identifier(consentId)}/revoke`,
    isRevokedConsent,
    signal,
    {
      method: "POST",
      headers: writeHeaders(key, csrf),
      body: JSON.stringify({ reason, expectedRevision }),
    },
  );
  if (
    reply.data.consentId !== consentId ||
    reply.data.revision !== expectedRevision + 1 ||
    reply.meta.revision !== reply.data.revision
  )
    throw invalidConsentResponse(reply, true);
  return reply;
}

export async function listConsents(
  childId: string,
  includeHistory = false,
  signal?: AbortSignal,
): Promise<ApiResponse<readonly Consent[]>> {
  const query = new URLSearchParams({ includeHistory: String(includeHistory) });
  const reply = await consentRequest(
    `/children/${identifier(childId)}/consents?${query}`,
    isConsentList,
    signal,
  );
  if (
    reply.data.some((consent) => consent.childId !== childId) ||
    reply.meta.hasMore === true ||
    reply.meta.nextCursor != null
  ) {
    throw invalidConsentResponse(reply);
  }
  return reply;
}
