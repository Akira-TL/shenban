import type { ApiMeta } from "../../member-invitations/contracts.ts";
import { MemberInvitationError, memberInvitationRequest } from "../../member-invitations/http.ts";
import {
  isEmptyGrantMeta,
  isGrantPageMeta,
  isGrantReadMeta,
  isGrantReply,
  isGrantWriteMeta,
} from "../api/metadata.ts";
import {
  isCursor,
  isObject,
  isOrigin,
  isPositiveInteger,
  isRevision,
  isUuid,
  noLaterThan,
  onlyKeys,
  sameId,
  sameInstant,
  sameSet,
} from "../api/primitives.ts";
import type { GrantReply } from "../api/contracts.ts";
import type {
  FamilyInvitation,
  FamilyInvitationBinding,
  FamilyInvitationContextReply,
  FamilyInvitationCreateQuery,
  FamilyInvitationCreateReply,
  FamilyInvitationPageQuery,
  FamilyInvitationPageReply,
  FamilyInvitationReadQuery,
  FamilyInvitationReadReply,
  FamilyInvitationOperationQuery,
  FamilyInvitationOperationReply,
} from "./contracts.ts";
import {
  isCreateBody,
  isCreatedFamilyInvitation,
  isFamilyInvitation,
  isFamilyInvitationContext,
  isFamilyInvitationOperation,
  isFamilyInvitations,
  status,
  timezone,
} from "./guards.ts";

function input(): MemberInvitationError {
  return new MemberInvitationError("请核对家庭、孩子、主监护关联及本次邀请内容。", {
    kind: "input",
  });
}

function invalid(requestId: string | null, write = false): MemberInvitationError {
  return new MemberInvitationError("家庭邀请返回内容与当前家庭、政策或原提交不一致，请重新核对。", {
    kind: "contract",
    requestId,
    outcomeUnknown: write,
  });
}

function bound(query: FamilyInvitationBinding, extra: readonly string[] = []): void {
  if (!(
    isObject(query) &&
    onlyKeys(query, [
      "childId",
      "familyId",
      "guardianId",
      "relationshipId",
      "relationshipRevision",
      "timezone",
      "dataOrigin",
      "signal",
      ...extra,
    ]) &&
    isUuid(query.childId) &&
    isUuid(query.familyId) &&
    isUuid(query.guardianId) &&
    isUuid(query.relationshipId) &&
    isPositiveInteger(query.relationshipRevision) &&
    timezone(query.timezone) &&
    isOrigin(query.dataOrigin) &&
    (query.signal === undefined || query.signal instanceof AbortSignal)
  ))
    throw input();
}

function matches(value: FamilyInvitation, query: FamilyInvitationBinding): boolean {
  return (
    sameId(value.childId, query.childId) &&
    sameId(value.familyId, query.familyId) &&
    sameId(value.inviterId, query.guardianId) &&
    value.dataOrigin === query.dataOrigin
  );
}

function current(value: FamilyInvitation, serverTime: string): boolean {
  return (
    noLaterThan(value.updatedAt, serverTime) &&
    (value.status === "invited"
      ? !noLaterThan(value.expiresAt, serverTime)
      : value.status !== "expired" || noLaterThan(value.expiresAt, serverTime))
  );
}

async function read<T, M extends ApiMeta>(
  path: string,
  guard: (value: unknown) => value is T,
  metaGuard: (value: unknown) => value is M,
  signal?: AbortSignal,
): Promise<GrantReply<T, M>> {
  const reply = await memberInvitationRequest(path, guard, new Headers(), signal, undefined, {
    metaGuard,
  });
  if (!metaGuard(reply.meta) || !onlyKeys(reply, ["data", "meta"]))
    throw invalid(reply.meta.requestId);
  return { data: reply.data, meta: reply.meta };
}

export async function readFamilyInvitationContext(
  query: FamilyInvitationBinding,
): Promise<FamilyInvitationContextReply> {
  bound(query);
  const reply = await read(
    `/children/${query.childId.toLowerCase()}/family-invitation-context`,
    isFamilyInvitationContext,
    isEmptyGrantMeta,
    query.signal,
  );
  const value = reply.data;
  if (!(
    sameId(value.childId, query.childId) &&
    sameId(value.familyId, query.familyId) &&
    sameId(value.guardianId, query.guardianId) &&
    sameId(value.relationshipId, query.relationshipId) &&
    value.relationshipRevision === query.relationshipRevision &&
    value.dataOrigin === query.dataOrigin &&
    (value.timezone === null ? !value.available : value.timezone === query.timezone) &&
    (!value.available ||
      (value.validUntil !== null && !noLaterThan(value.validUntil, reply.meta.serverTime)))
  ))
    throw invalid(reply.meta.requestId);
  return reply;
}

export async function readFamilyInvitationPage(
  query: FamilyInvitationPageQuery,
): Promise<FamilyInvitationPageReply> {
  bound(query, ["q", "role", "status", "limit", "cursor"]);
  if (
    (query.q !== undefined &&
      (typeof query.q !== "string" || [...query.q.normalize("NFC").trim()].length > 100)) ||
    (query.role !== undefined && query.role !== "co_guardian") ||
    (query.status !== undefined && !status(query.status)) ||
    (query.limit !== undefined && (!isPositiveInteger(query.limit) || query.limit > 100)) ||
    (query.cursor !== undefined && !isCursor(query.cursor))
  )
    throw input();
  const parameters = new URLSearchParams({ limit: String(query.limit ?? 20) });
  if (query.q?.trim()) parameters.set("q", query.q.normalize("NFC").trim());
  if (query.role) parameters.set("role", query.role);
  if (query.status) parameters.set("status", query.status);
  if (query.cursor) parameters.set("cursor", query.cursor);
  const reply = await read(
    `/children/${query.childId.toLowerCase()}/family-invitations?${parameters}`,
    isFamilyInvitations,
    isGrantPageMeta,
    query.signal,
  );
  if (
    reply.data.length > (query.limit ?? 20) ||
    (reply.meta.hasMore && (!reply.data.length || reply.meta.nextCursor === query.cursor)) ||
    reply.data.some(
      (value) =>
        !matches(value, query) ||
        !current(value, reply.meta.serverTime) ||
        (query.role !== undefined && value.role !== query.role) ||
        (query.status !== undefined && value.status !== query.status),
    )
  )
    throw invalid(reply.meta.requestId);
  return reply;
}

export async function readFamilyInvitation(
  query: FamilyInvitationReadQuery,
): Promise<FamilyInvitationReadReply> {
  bound(query, ["invitationId", "minimumRevision"]);
  if (
    !isUuid(query.invitationId) ||
    (query.minimumRevision !== undefined && !isRevision(query.minimumRevision))
  )
    throw input();
  const reply = await read(
    `/children/${query.childId.toLowerCase()}/family-invitations/${query.invitationId.toLowerCase()}`,
    isFamilyInvitation,
    isGrantReadMeta,
    query.signal,
  );
  if (
    !matches(reply.data, query) ||
    !sameId(reply.data.invitationId, query.invitationId) ||
    reply.meta.revision !== reply.data.revision ||
    reply.data.revision < (query.minimumRevision ?? 0) ||
    !current(reply.data, reply.meta.serverTime)
  )
    throw invalid(reply.meta.requestId);
  return reply;
}

export async function readFamilyInvitationOperation(
  query: FamilyInvitationOperationQuery,
): Promise<FamilyInvitationOperationReply> {
  bound(query, ["operationId"]);
  if (!isUuid(query.operationId)) throw input();
  const reply = await read(
    `/children/${query.childId.toLowerCase()}/family-invitation-operations/${query.operationId.toLowerCase()}`,
    isFamilyInvitationOperation,
    isGrantWriteMeta,
    query.signal,
  );
  if (
    !sameId(reply.data.operationId, query.operationId) ||
    !sameId(reply.data.childId, query.childId) ||
    !matches(reply.data.result, query) ||
    !sameId(reply.meta.operationId, query.operationId) ||
    reply.meta.revision !== reply.data.result.revision ||
    !noLaterThan(reply.data.result.updatedAt, reply.meta.serverTime)
  )
    throw invalid(reply.meta.requestId);
  return reply;
}

export async function createFamilyInvitation(
  query: FamilyInvitationCreateQuery,
): Promise<FamilyInvitationCreateReply> {
  bound(query, ["body", "context", "idempotencyKey", "csrfToken"]);
  if (
    !isCreateBody(query.body) ||
    !isUuid(query.idempotencyKey) ||
    typeof query.csrfToken !== "string" ||
    !/^[\x21-\x7e]{1,4096}$/.test(query.csrfToken) ||
    !isGrantReply(query.context, isFamilyInvitationContext, isEmptyGrantMeta)
  )
    throw input();
  const policy = query.context.data;
  const body = query.body;
  const rule = policy.rules.find((item) => item.role === body.role);
  if (
    !policy.available ||
    !rule ||
    policy.validUntil === null ||
    !sameId(body.childId, query.childId) ||
    !sameId(policy.childId, query.childId) ||
    !sameId(policy.familyId, query.familyId) ||
    !sameId(policy.guardianId, query.guardianId) ||
    !sameId(policy.relationshipId, query.relationshipId) ||
    policy.relationshipRevision !== query.relationshipRevision ||
    policy.dataOrigin !== query.dataOrigin ||
    policy.timezone !== query.timezone ||
    body.policyVersion !== policy.policyVersion ||
    body.policyDigest !== policy.policyDigest ||
    noLaterThan(body.expiresAt, query.context.meta.serverTime) ||
    !noLaterThan(body.expiresAt, policy.validUntil)
  )
    throw input();
  if (query.signal?.aborted)
    throw new MemberInvitationError("邀请创建已取消，本次尚未发送。", { kind: "aborted" });
  const submitted = { ...body, childId: body.childId.toLowerCase() };
  const headers = new Headers({
    "Content-Type": "application/json",
    "Idempotency-Key": query.idempotencyKey,
    "X-CSRF-Token": query.csrfToken,
  });
  const reply = await memberInvitationRequest(
    "/family-invitations",
    isCreatedFamilyInvitation,
    headers,
    query.signal,
    submitted,
    { metaGuard: isGrantWriteMeta },
  );
  const value = reply.data;
  if (
    !isGrantWriteMeta(reply.meta) ||
    !matches(value, query) ||
    value.name !== body.name ||
    value.role !== body.role ||
    value.policyVersion !== body.policyVersion ||
    value.policyDigest !== body.policyDigest ||
    !sameSet(value.scopes, rule.actions) ||
    !sameInstant(value.expiresAt, body.expiresAt) ||
    reply.meta.revision !== value.revision ||
    !sameId(reply.meta.operationId, query.idempotencyKey) ||
    !noLaterThan(value.updatedAt, reply.meta.serverTime) ||
    (value.acceptancePath !== null && !current(value, reply.meta.serverTime)) ||
    !onlyKeys(reply, ["data", "meta"])
  )
    throw invalid(reply.meta.requestId, true);
  return { data: value, meta: reply.meta };
}
