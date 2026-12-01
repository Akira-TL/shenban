import type { InvitationAcceptedResponse } from "./contracts.ts";
import {
  invalidMemberInvitationResponse,
  MemberInvitationError,
  memberInvitationRequest,
} from "./http.ts";
import { isInvitationAccepted, isInvitationMutationMeta } from "./lifecycle-guards.ts";
import { isUuid, noLaterThan } from "./primitives.ts";

export async function readInvitationAcceptanceOperation(
  invitationId: string,
  operationId: string,
  signal?: AbortSignal,
): Promise<InvitationAcceptedResponse> {
  if (!isUuid(invitationId) || !isUuid(operationId))
    throw new MemberInvitationError("请提供完整的原邀请和原操作标识。", { kind: "input" });
  const query = new URLSearchParams({ invitationId: invitationId.toLowerCase() });
  const reply = await memberInvitationRequest(
    `/invitation-acceptance-operations/${operationId.toLowerCase()}?${query}`,
    isInvitationAccepted,
    new Headers(),
    signal,
    undefined,
    { expectedStatus: 200, metaGuard: isInvitationMutationMeta },
  );
  if (
    !isInvitationMutationMeta(reply.meta) ||
    reply.data.invitationId.toLowerCase() !== invitationId.toLowerCase() ||
    reply.data.operationId.toLowerCase() !== operationId.toLowerCase() ||
    reply.meta.operationId.toLowerCase() !== operationId.toLowerCase() ||
    reply.meta.revision !== reply.data.invitationRevision ||
    !noLaterThan(reply.data.acceptedAt, reply.meta.serverTime)
  )
    throw invalidMemberInvitationResponse(reply);
  return { data: reply.data, meta: reply.meta };
}
