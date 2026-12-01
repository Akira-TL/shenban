import { noLaterThan } from "../member-invitations/primitives.ts";
import type {
  MemberOrganizationsResponse,
  MemberSummaryResponse,
  ReadMemberOrganizationsOptions,
  ReadMemberSummaryOptions,
} from "./contracts.ts";
import {
  isMemberOrganizationsMeta,
  isMemberSummary,
  isMemberSummaryMeta,
  isOrganizationChoices,
} from "./guards.ts";
import { invalidResponse, readRequest } from "./http.ts";
import { identifier, organizationHeaders, organizationQuery } from "./input.ts";

export async function readMemberOrganizations(
  options: ReadMemberOrganizationsOptions = {},
): Promise<MemberOrganizationsResponse> {
  const query = organizationQuery(options);
  const limit = options.limit ?? 20;
  const reply = await readRequest(
    `/ops/member-organizations?${query}`,
    isOrganizationChoices,
    new Headers(),
    options.signal,
    isMemberOrganizationsMeta,
  );
  if (
    !isMemberOrganizationsMeta(reply.meta) ||
    reply.data.length > limit ||
    (reply.meta.hasMore && reply.data.length !== limit) ||
    reply.meta.nextCursor === options.cursor ||
    reply.data.some((choice) => noLaterThan(choice.expiresAt, reply.meta.serverTime))
  )
    throw invalidResponse(reply);
  return { data: reply.data, meta: reply.meta };
}

export async function readMemberSummary(
  options: ReadMemberSummaryOptions,
): Promise<MemberSummaryResponse> {
  const org = identifier(options.orgId);
  const reply = await readRequest(
    "/ops/members/summary",
    isMemberSummary,
    organizationHeaders(org),
    options.signal,
    isMemberSummaryMeta,
  );
  if (!isMemberSummaryMeta(reply.meta) || reply.data.orgId.toLowerCase() !== org)
    throw invalidResponse(reply);
  return { data: reply.data, meta: reply.meta };
}
