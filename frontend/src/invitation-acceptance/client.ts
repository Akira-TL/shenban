import type {
  AcceptMemberInvitationBody,
  ApiResponse,
  MemberInvitationMutationMeta,
} from "../member-invitations/contracts.ts";
import { MemberInvitationError, memberInvitationRequest } from "../member-invitations/http.ts";
import {
  isAcceptMemberInvitationBody,
  isInvitationMutationMeta,
} from "../member-invitations/lifecycle-guards.ts";
import { isUuid, noLaterThan } from "../member-invitations/primitives.ts";
import { sameId } from "../grants/api/primitives.ts";
import type { AcceptanceReference } from "./contracts.ts";
import { isAcceptanceReceipt, type AcceptanceReceipt } from "./receipt.ts";

interface AcceptanceBinding extends AcceptanceReference {
  readonly userId: string;
}

interface AcceptanceReply extends ApiResponse<AcceptanceReceipt> {
  readonly meta: MemberInvitationMutationMeta;
}

interface Submission {
  readonly body: AcceptMemberInvitationBody;
  readonly csrfToken: string;
}

export function acceptanceRejection(error: MemberInvitationError): string {
  if (error.status === 403)
    return "当前账号没有接受权限，或本次核验未通过。请核对受邀账号和核验编号。";
  if (error.status === 404) return "这份邀请对当前账号不可用，请联系邀请人核对原链接。";
  if (error.status === 410) return "邀请或核验编号已过期，请联系邀请人重新核验或取得新邀请。";
  if (error.status === 409 && error.details?.code !== "IDEMPOTENCY_MISMATCH")
    return "邀请、权限或关系状态已变化。本次确认未生效，请联系邀请人核对。";
  return error.message;
}

async function requestReceipt(
  binding: AcceptanceBinding,
  signal?: AbortSignal,
  submission?: Submission,
): Promise<AcceptanceReply> {
  if (!isUuid(binding.invitationId) || !isUuid(binding.operationId) || !isUuid(binding.userId))
    throw new MemberInvitationError("请核对当前账号、邀请和操作标识。", { kind: "input" });
  if (signal?.aborted)
    throw new MemberInvitationError("已停止等待，请重新核对后继续。", { kind: "aborted" });

  const invitationId = binding.invitationId.toLowerCase();
  const operationId = binding.operationId.toLowerCase();
  const headers = new Headers();
  let body: AcceptMemberInvitationBody | undefined;
  if (submission) {
    if (!isAcceptMemberInvitationBody(submission.body))
      throw new MemberInvitationError("请填写原邀请令牌和准确的核验编号。", { kind: "input" });
    const csrf = submission.csrfToken;
    if (typeof csrf !== "string" || csrf !== csrf.trim() || !/^[\x21-\x7e]{1,4096}$/.test(csrf))
      throw new MemberInvitationError("请重新核对接受账号。", { kind: "input" });
    headers.set("Content-Type", "application/json");
    headers.set("Idempotency-Key", operationId);
    headers.set("X-CSRF-Token", csrf);
    body = { token: submission.body.token, identityProofRef: submission.body.identityProofRef };
  }
  const path = submission
    ? `/invitations/${invitationId}/accept`
    : `/invitation-acceptance-operations/${operationId}?invitationId=${invitationId}`;
  const { data, meta } = await memberInvitationRequest(
    path,
    isAcceptanceReceipt,
    headers,
    signal,
    body,
    { expectedStatus: 200, metaGuard: isInvitationMutationMeta },
  );
  if (
    !isInvitationMutationMeta(meta) ||
    !sameId(data.invitationId, invitationId) ||
    !sameId(data.acceptedBy, binding.userId) ||
    !sameId(data.operationId, operationId) ||
    !sameId(meta.operationId, operationId) ||
    meta.revision !== data.invitationRevision ||
    !noLaterThan(data.acceptedAt, meta.serverTime)
  )
    throw new MemberInvitationError("这份回执与当前账号或原操作不一致，请查询原接受记录。", {
      kind: "contract",
      outcomeUnknown: submission !== undefined,
      requestId: meta.requestId,
    });
  return { data, meta };
}

export function acceptInvitation(
  binding: AcceptanceBinding,
  body: AcceptMemberInvitationBody,
  csrfToken: string,
  signal?: AbortSignal,
): Promise<AcceptanceReply> {
  return requestReceipt(binding, signal, { body, csrfToken });
}

export function readAcceptanceOperation(
  binding: AcceptanceBinding,
  signal?: AbortSignal,
): Promise<AcceptanceReply> {
  return requestReceipt(binding, signal);
}
