import { MemberInvitationError, memberInvitationRequest } from "../../member-invitations/http.ts";
import { normalizedText } from "../../member-invitations/primitives.ts";
import type { ApiMeta } from "../../member-invitations/contracts.ts";
import type { GrantReply, GrantWriteMeta } from "../api/contracts.ts";
import { writeHeaders } from "../api/input.ts";
import { isGrantWriteMeta } from "../api/metadata.ts";
import {
  isObject,
  isOrigin,
  isPositiveInteger,
  isUuid,
  noLaterThan,
  onlyKeys,
  sameId,
  sameInstant,
} from "../api/primitives.ts";
import type { FamilyInvitationBinding } from "../family-invitations/contracts.ts";
import { isFamilyInvitation, timezone } from "../family-invitations/guards.ts";
import { isFamilyMember } from "../family-members/guards.ts";
import { belongs, eligible, idOf, revoked, sameSubject, validReason } from "./model.ts";
import type { FamilyResource, PendingRevocation, RevocationKind } from "./model.ts";
import { isPending } from "./pending.ts";

interface RevocationOperation {
  readonly childId: string;
  readonly operationId: string;
  readonly status: "completed";
  readonly result: FamilyResource;
}

export function invalidReceipt(requestId: string | null, write = false): MemberInvitationError {
  return new MemberInvitationError("撤销响应中的对象、版本或原操作标识不一致。", {
    kind: "contract",
    requestId,
    outcomeUnknown: write,
  });
}

function input(): MemberInvitationError {
  return new MemberInvitationError("请核对当前孩子、撤销对象、原因及版本。", { kind: "input" });
}

function check(binding: FamilyInvitationBinding, pending: PendingRevocation): void {
  if (
    !isObject(binding) ||
    !onlyKeys(binding, [
      "childId",
      "familyId",
      "guardianId",
      "relationshipId",
      "relationshipRevision",
      "dataOrigin",
      "timezone",
      "signal",
    ]) ||
    !isUuid(binding.childId) ||
    !isUuid(binding.familyId) ||
    !isUuid(binding.guardianId) ||
    !isUuid(binding.relationshipId) ||
    !isPositiveInteger(binding.relationshipRevision) ||
    !isOrigin(binding.dataOrigin) ||
    !timezone(binding.timezone) ||
    !isPending(pending) ||
    (binding.signal !== undefined && !(binding.signal instanceof AbortSignal)) ||
    (pending.kind === "relationship" && sameId(binding.relationshipId, pending.targetId))
  )
    throw input();
}

function resource(kind: RevocationKind, value: unknown): value is FamilyResource {
  return kind === "invitation" ? isFamilyInvitation(value) : isFamilyMember(value);
}

function receipt(
  binding: FamilyInvitationBinding,
  pending: PendingRevocation,
  target: FamilyResource,
  meta: ApiMeta,
  before?: FamilyResource,
): GrantReply<FamilyResource, GrantWriteMeta> {
  if (
    !isGrantWriteMeta(meta) ||
    !sameId(meta.operationId, pending.operationId) ||
    meta.revision !== target.revision ||
    target.revision !== pending.expectedRevision + 1 ||
    !belongs(target, binding) ||
    !sameId(idOf(target), pending.targetId) ||
    !revoked(target) ||
    !noLaterThan(target.updatedAt, meta.serverTime) ||
    (before && (!sameSubject(before, target) || !noLaterThan(before.updatedAt, target.updatedAt)))
  )
    throw invalidReceipt(meta.requestId, before !== undefined);
  if (
    before &&
    "guardianId" in before &&
    "guardianId" in target &&
    (before.verifiedAt === null ||
      target.verifiedAt === null ||
      !sameInstant(before.verifiedAt, target.verifiedAt) ||
      (before.archivedAt === null || target.archivedAt === null
        ? before.archivedAt !== target.archivedAt
        : !sameInstant(before.archivedAt, target.archivedAt)))
  )
    throw invalidReceipt(meta.requestId, true);
  return { data: target, meta };
}

export async function writeRevocation(
  binding: FamilyInvitationBinding,
  target: FamilyResource,
  pending: PendingRevocation,
  reason: string,
  csrfToken: string,
  now: number,
): Promise<GrantReply<FamilyResource, GrantWriteMeta>> {
  check(binding, pending);
  if (
    !resource(pending.kind, target) ||
    !belongs(target, binding) ||
    !sameId(idOf(target), pending.targetId) ||
    target.revision !== pending.expectedRevision ||
    !Number.isFinite(now) ||
    !eligible(target, now) ||
    typeof reason !== "string" ||
    !validReason(reason, pending.kind)
  )
    throw input();
  const headers = writeHeaders(pending.operationId, csrfToken);
  if (binding.signal?.aborted)
    throw new MemberInvitationError("提交已取消，撤销请求尚未发送。", { kind: "aborted" });
  const path = pending.kind === "invitation" ? "family-invitations" : "guardian-relationships";
  const reply = await memberInvitationRequest(
    `/children/${binding.childId.toLowerCase()}/${path}/${pending.targetId.toLowerCase()}/revoke`,
    (value): value is FamilyResource => resource(pending.kind, value),
    headers,
    binding.signal,
    { reason: normalizedText(reason), expectedRevision: pending.expectedRevision },
    { expectedStatus: 200, metaGuard: isGrantWriteMeta },
  );
  return receipt(binding, pending, reply.data, reply.meta, target);
}

export async function readRevocationOperation(
  binding: FamilyInvitationBinding,
  pending: PendingRevocation,
): Promise<GrantReply<FamilyResource, GrantWriteMeta>> {
  check(binding, pending);
  const path =
    pending.kind === "invitation"
      ? "family-invitation-revocation-operations"
      : "family-relationship-operations";
  const reply = await memberInvitationRequest(
    `/children/${binding.childId.toLowerCase()}/${path}/${pending.operationId.toLowerCase()}`,
    (value): value is RevocationOperation =>
      isObject(value) &&
      onlyKeys(value, ["operationId", "childId", "status", "result"]) &&
      "operationId" in value &&
      isUuid(value.operationId) &&
      sameId(value.operationId, pending.operationId) &&
      "childId" in value &&
      isUuid(value.childId) &&
      sameId(value.childId, binding.childId) &&
      "status" in value &&
      value.status === "completed" &&
      "result" in value &&
      resource(pending.kind, value.result),
    new Headers(),
    binding.signal,
    undefined,
    { metaGuard: isGrantWriteMeta },
  );
  return receipt(binding, pending, reply.data.result, reply.meta);
}
