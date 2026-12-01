import { noLaterThan, sameInstant, sameSet } from "../member-invitations/primitives.ts";
import type {
  Member,
  MemberMutationOperationResponse,
  MemberResponse,
  PatchMember,
  PatchMemberOptions,
  PatchedMemberResponse,
  ReadMemberOperationOptions,
  ReadMemberOptions,
} from "./contracts.ts";
import {
  isMemberMutationMeta,
  isMemberMutationOperation,
  isMemberReadMeta,
  isMemberView,
} from "./guards.ts";
import { invalidResponse, patchRequest, readRequest } from "./http.ts";
import { identifier, organizationHeaders, patchBody, writeHeaders } from "./input.ts";

function matchesAssignment(member: Member, body: PatchMember): boolean {
  return (
    member.revision === body.expectedRevision + 1 &&
    (body.role === undefined || member.role === body.role) &&
    (body.status === undefined || member.status === body.status) &&
    (body.expiresAt === undefined || sameInstant(member.expiresAt, body.expiresAt)) &&
    (body.resourceIds === undefined ||
      sameSet(
        member.resources.map((id) => id.toLowerCase()),
        body.resourceIds,
      )) &&
    (body.actions === undefined || sameSet(member.actions, body.actions))
  );
}

export async function readMember(options: ReadMemberOptions): Promise<MemberResponse> {
  const org = identifier(options.orgId);
  const id = identifier(options.membershipId);
  const reply = await readRequest(
    `/ops/members/${id}`,
    isMemberView,
    organizationHeaders(org),
    options.signal,
    isMemberReadMeta,
  );
  if (
    !isMemberReadMeta(reply.meta) ||
    reply.data.orgId.toLowerCase() !== org ||
    reply.data.membershipId.toLowerCase() !== id ||
    reply.meta.revision !== reply.data.revision ||
    !noLaterThan(reply.data.updatedAt, reply.meta.serverTime)
  )
    throw invalidResponse(reply);
  return { data: reply.data, meta: reply.meta };
}

export async function patchMember(options: PatchMemberOptions): Promise<PatchedMemberResponse> {
  const org = identifier(options.orgId);
  const id = identifier(options.membershipId);
  const body = patchBody(options.body);
  const headers = writeHeaders(org, options.csrfToken, options.idempotencyKey);
  const key = options.idempotencyKey.toLowerCase();
  headers.set("If-Match", String(body.expectedRevision));
  const reply = await patchRequest(
    `/ops/members/${id}`,
    isMemberView,
    headers,
    body,
    options.signal,
  );
  if (
    !isMemberMutationMeta(reply.meta) ||
    reply.data.orgId.toLowerCase() !== org ||
    reply.data.membershipId.toLowerCase() !== id ||
    reply.meta.operationId.toLowerCase() !== key ||
    reply.meta.revision !== reply.data.revision ||
    !matchesAssignment(reply.data, body) ||
    !noLaterThan(reply.data.updatedAt, reply.meta.serverTime)
  )
    throw invalidResponse(reply, true);
  return { data: reply.data, meta: reply.meta };
}

export async function readMemberOperation(
  options: ReadMemberOperationOptions,
): Promise<MemberMutationOperationResponse> {
  const org = identifier(options.orgId);
  const id = identifier(options.operationId);
  const query = new URLSearchParams({ orgId: org });
  const reply = await readRequest(
    `/member-operations/${id}?${query}`,
    isMemberMutationOperation,
    organizationHeaders(org),
    options.signal,
    isMemberMutationMeta,
  );
  if (
    !isMemberMutationMeta(reply.meta) ||
    reply.data.orgId.toLowerCase() !== org ||
    reply.data.operationId.toLowerCase() !== id ||
    reply.meta.operationId.toLowerCase() !== id ||
    reply.meta.revision !== reply.data.result.revision ||
    !noLaterThan(reply.data.result.updatedAt, reply.meta.serverTime)
  )
    throw invalidResponse(reply);
  return { data: reply.data, meta: reply.meta };
}
