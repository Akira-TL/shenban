import type { MemberInvitationPageOptions, MemberInvitationPageResponse } from "./contracts.ts";
import {
  invalidMemberInvitationResponse,
  MemberInvitationError,
  memberInvitationRequest,
} from "./http.ts";
import {
  isMemberInvitationList,
  isMemberInvitationPageMeta,
  isMemberInvitationPageOptions,
  matchesMemberInvitationPage,
} from "./listing-guards.ts";
import { cursorMatchesOptions, invitationCursor } from "./paging.ts";
import { normalizedText } from "./primitives.ts";

export async function readMemberInvitationPage(
  options: MemberInvitationPageOptions,
  signal?: AbortSignal,
): Promise<MemberInvitationPageResponse> {
  if (!isMemberInvitationPageOptions(options))
    throw new MemberInvitationError("请核对机构、搜索内容、角色、邀请状态及分页条件。", {
      kind: "input",
    });
  const selected: MemberInvitationPageOptions = {
    orgId: options.orgId.toLowerCase(),
    q: normalizedText(options.q ?? ""),
    role: options.role,
    status: options.status,
    limit: options.limit ?? 20,
    cursor: options.cursor,
  };
  if (selected.cursor !== undefined) {
    const cursor = invitationCursor(selected.cursor);
    if (cursor === null || !cursorMatchesOptions(cursor, selected))
      throw new MemberInvitationError("邀请分页位置与机构或筛选条件不一致，请从第一页重新读取。", {
        kind: "input",
      });
  }
  const query = new URLSearchParams({ limit: String(selected.limit) });
  if (selected.q !== "") query.set("q", selected.q ?? "");
  if (selected.role !== undefined) query.set("role", selected.role);
  if (selected.status !== undefined) query.set("status", selected.status);
  if (selected.cursor !== undefined) query.set("cursor", selected.cursor);
  const reply = await memberInvitationRequest(
    `/ops/member-invitations?${query}`,
    isMemberInvitationList,
    new Headers({ "X-Organization-ID": selected.orgId }),
    signal,
    undefined,
    { method: "GET", expectedStatus: 200, metaGuard: isMemberInvitationPageMeta },
  );
  if (!isMemberInvitationPageMeta(reply.meta)) throw invalidMemberInvitationResponse(reply);
  const page: MemberInvitationPageResponse = { data: reply.data, meta: reply.meta };
  if (!matchesMemberInvitationPage(page, selected)) throw invalidMemberInvitationResponse(page);
  return page;
}
