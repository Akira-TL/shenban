import type {
  AcceptMemberInvitationBody,
  InvitationAcceptedResponse,
  RevokeMemberInvitationBody,
  RevokedMemberInvitationResponse,
} from "./contracts.ts";
import { isMemberInvitation } from "./guards.ts";
import {
  invalidMemberInvitationResponse,
  MemberInvitationError,
  memberInvitationRequest,
} from "./http.ts";
import {
  isAcceptMemberInvitationBody,
  isInvitationAccepted,
  isInvitationMutationMeta,
  isRevokeMemberInvitationBody,
} from "./lifecycle-guards.ts";
import { isUuid, noLaterThan, normalizedText } from "./primitives.ts";

function writeHeaders(key: string, csrf: string): Headers {
  if (
    !isUuid(key) ||
    typeof csrf !== "string" ||
    csrf !== csrf.trim() ||
    !/^[\x21-\x7e]{1,4096}$/.test(csrf)
  )
    throw new MemberInvitationError("请提供稳定的原提交标识和实际会话验证信息。", {
      kind: "input",
    });
  return new Headers({
    "Content-Type": "application/json",
    "Idempotency-Key": key,
    "X-CSRF-Token": csrf,
  });
}

export async function revokeMemberInvitation(
  orgId: string,
  invitationId: string,
  body: RevokeMemberInvitationBody,
  key: string,
  csrf: string,
  signal?: AbortSignal,
): Promise<RevokedMemberInvitationResponse> {
  if (!isUuid(orgId) || !isUuid(invitationId))
    throw new MemberInvitationError("请提供完整的原机构和邀请标识。", { kind: "input" });
  if (!isRevokeMemberInvitationBody(body))
    throw new MemberInvitationError("请提供撤销原因及邀请的当前版本。", { kind: "input" });
  const submitted: RevokeMemberInvitationBody = {
    reason: normalizedText(body.reason),
    expectedRevision: body.expectedRevision,
  };
  const org = orgId.toLowerCase();
  const id = invitationId.toLowerCase();
  const headers = writeHeaders(key, csrf);
  headers.set("X-Organization-ID", org);
  const reply = await memberInvitationRequest(
    `/ops/member-invitations/${id}/revoke`,
    isMemberInvitation,
    headers,
    signal,
    submitted,
    { method: "POST", expectedStatus: 200, metaGuard: isInvitationMutationMeta },
  );
  const invitation = reply.data;
  if (
    !isInvitationMutationMeta(reply.meta) ||
    invitation.targetId.toLowerCase() !== org ||
    invitation.invitationId.toLowerCase() !== id ||
    invitation.status !== "revoked" ||
    invitation.revision !== submitted.expectedRevision + 1 ||
    reply.meta.revision !== invitation.revision ||
    reply.meta.operationId.toLowerCase() !== key.toLowerCase() ||
    !noLaterThan(invitation.updatedAt, reply.meta.serverTime) ||
    noLaterThan(invitation.expiresAt, invitation.updatedAt)
  )
    throw invalidMemberInvitationResponse(reply, true);
  return { data: invitation, meta: reply.meta };
}

export async function acceptMemberInvitation(
  invitationId: string,
  body: AcceptMemberInvitationBody,
  key: string,
  csrf: string,
  signal?: AbortSignal,
): Promise<InvitationAcceptedResponse> {
  if (!isUuid(invitationId))
    throw new MemberInvitationError("请提供完整的邀请标识。", { kind: "input" });
  if (!isAcceptMemberInvitationBody(body))
    throw new MemberInvitationError("请提供原始邀请令牌和准确的身份核验引用。", { kind: "input" });
  const submitted: AcceptMemberInvitationBody = {
    token: body.token,
    identityProofRef: body.identityProofRef,
  };
  const id = invitationId.toLowerCase();
  const reply = await memberInvitationRequest(
    `/invitations/${id}/accept`,
    isInvitationAccepted,
    writeHeaders(key, csrf),
    signal,
    submitted,
    { method: "POST", expectedStatus: 200, metaGuard: isInvitationMutationMeta },
  );
  const accepted = reply.data;
  if (
    !isInvitationMutationMeta(reply.meta) ||
    accepted.invitationId.toLowerCase() !== id ||
    accepted.operationId.toLowerCase() !== key.toLowerCase() ||
    reply.meta.operationId.toLowerCase() !== accepted.operationId.toLowerCase() ||
    reply.meta.revision !== accepted.invitationRevision ||
    !noLaterThan(accepted.acceptedAt, reply.meta.serverTime)
  )
    throw invalidMemberInvitationResponse(reply, true);
  return { data: accepted, meta: reply.meta };
}
