import type {
  ApiResponse,
  CreatedMemberInvitationResponse,
  CreateMemberInvitationBody,
  MemberInvitationContext,
  MemberInvitationOperation,
  MemberInvitationResponse,
} from "./contracts.ts";
import {
  isCreatedMemberInvitation,
  isCreateMemberInvitationBody,
  isMemberInvitation,
  isMemberInvitationContext,
  isMemberInvitationOperation,
  isUuid,
  noLaterThan,
  normalizedText,
  sameInstant,
  sameSet,
} from "./guards.ts";
import {
  invalidMemberInvitationResponse,
  MemberInvitationError,
  memberInvitationRequest,
} from "./http.ts";

function identifier(value: string): string {
  if (!isUuid(value))
    throw new MemberInvitationError("请提供完整的原机构、邀请或操作标识。", { kind: "input" });
  return value.toLowerCase();
}

function organizationHeaders(orgId: string): Headers {
  return new Headers({ "X-Organization-ID": orgId });
}

export async function readInvitationContext(
  orgId: string,
  signal?: AbortSignal,
): Promise<ApiResponse<MemberInvitationContext>> {
  const org = identifier(orgId);
  const reply = await memberInvitationRequest(
    "/ops/member-invitations/context",
    isMemberInvitationContext,
    organizationHeaders(org),
    signal,
  );
  if (
    reply.data.orgId.toLowerCase() !== org ||
    reply.data.policy.orgId.toLowerCase() !== org ||
    reply.meta.revision !== null ||
    reply.meta.operationId !== null ||
    (reply.data.policy.approvedAt !== null &&
      !noLaterThan(reply.data.policy.approvedAt, reply.meta.serverTime))
  )
    throw invalidMemberInvitationResponse(reply);
  return reply;
}

export async function createMemberInvitation(
  orgId: string,
  body: CreateMemberInvitationBody,
  key: string,
  csrf: string,
  signal?: AbortSignal,
): Promise<CreatedMemberInvitationResponse> {
  const org = identifier(orgId);
  if (!isCreateMemberInvitationBody(body))
    throw new MemberInvitationError("请核对邀请对象、姓名、角色、资源、动作和成员有效期。", {
      kind: "input",
    });
  if (
    !isUuid(key) ||
    typeof csrf !== "string" ||
    csrf !== csrf.trim() ||
    !/^[\x21-\x7e]{1,4096}$/.test(csrf)
  )
    throw new MemberInvitationError("请提供稳定的原提交标识和实际会话验证信息。", {
      kind: "input",
    });
  const submitted: CreateMemberInvitationBody = {
    inviteeContact: normalizedText(body.inviteeContact),
    name: normalizedText(body.name),
    role: body.role,
    resourceIds: [...new Set(body.resourceIds.map((id) => id.toLowerCase()))].sort(),
    actions: [...new Set(body.actions.map(normalizedText))].sort(),
    expiresAt: body.expiresAt,
  };
  const headers = organizationHeaders(org);
  headers.set("Content-Type", "application/json");
  headers.set("Idempotency-Key", key);
  headers.set("X-CSRF-Token", csrf);
  const reply = await memberInvitationRequest(
    "/ops/members",
    isCreatedMemberInvitation,
    headers,
    signal,
    submitted,
  );
  const invitation = reply.data;
  if (
    invitation.targetId.toLowerCase() !== org ||
    invitation.name !== submitted.name ||
    invitation.role !== submitted.role ||
    !sameSet(
      invitation.resourceIds.map((id) => id.toLowerCase()),
      submitted.resourceIds,
    ) ||
    !sameSet(invitation.scopes, submitted.actions) ||
    !sameInstant(invitation.memberExpiresAt, submitted.expiresAt) ||
    reply.meta.revision !== invitation.revision ||
    reply.meta.operationId?.toLowerCase() !== key.toLowerCase() ||
    !noLaterThan(invitation.updatedAt, reply.meta.serverTime)
  )
    throw invalidMemberInvitationResponse(reply, true);
  if (reply.meta.operationId === null || reply.meta.revision === null)
    throw invalidMemberInvitationResponse(reply, true);
  return {
    data: invitation,
    meta: { ...reply.meta, operationId: reply.meta.operationId, revision: reply.meta.revision },
  };
}

export async function readMemberInvitation(
  orgId: string,
  invitationId: string,
  signal?: AbortSignal,
): Promise<MemberInvitationResponse> {
  const org = identifier(orgId);
  const id = identifier(invitationId);
  const reply = await memberInvitationRequest(
    `/ops/member-invitations/${id}`,
    isMemberInvitation,
    organizationHeaders(org),
    signal,
  );
  const invitation = reply.data;
  if (
    invitation.targetId.toLowerCase() !== org ||
    invitation.invitationId.toLowerCase() !== id ||
    reply.meta.revision !== invitation.revision ||
    reply.meta.operationId !== null ||
    !noLaterThan(invitation.updatedAt, reply.meta.serverTime) ||
    (invitation.status === "invited" && noLaterThan(invitation.expiresAt, reply.meta.serverTime)) ||
    (invitation.status === "expired" && !noLaterThan(invitation.expiresAt, reply.meta.serverTime))
  )
    throw invalidMemberInvitationResponse(reply);
  if (reply.meta.revision === null) throw invalidMemberInvitationResponse(reply);
  return { data: invitation, meta: { ...reply.meta, revision: reply.meta.revision } };
}

export async function readMemberInvitationOperation(
  orgId: string,
  operationId: string,
  signal?: AbortSignal,
): Promise<ApiResponse<MemberInvitationOperation>> {
  const org = identifier(orgId);
  const id = identifier(operationId);
  const query = new URLSearchParams({ orgId: org });
  const reply = await memberInvitationRequest(
    `/member-invitation-operations/${id}?${query}`,
    isMemberInvitationOperation,
    organizationHeaders(org),
    signal,
  );
  if (
    reply.data.orgId.toLowerCase() !== org ||
    reply.data.result.targetId.toLowerCase() !== org ||
    reply.data.operationId.toLowerCase() !== id ||
    reply.meta.operationId !== null ||
    reply.meta.revision !== null ||
    !noLaterThan(reply.data.result.createdAt, reply.meta.serverTime)
  )
    throw invalidMemberInvitationResponse(reply);
  return reply;
}
