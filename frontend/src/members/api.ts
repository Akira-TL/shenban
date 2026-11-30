import type { MemberFieldError, MemberPageOptions, MemberPageResponse } from "./contracts.ts";
import {
  isMemberCursor,
  isMemberIdentifier,
  isMemberRole,
  isMemberStatus,
  matchesMemberPage,
  memberFieldMessage,
} from "./guards.ts";
import { MemberError, memberRequest } from "./http.ts";

export { MemberError } from "./http.ts";

function queryOptions(options: MemberPageOptions): URLSearchParams {
  if (typeof options !== "object" || options === null || Array.isArray(options))
    throw new MemberError("请提供当前机构及有效的成员查询条件。", { kind: "input" });
  const { orgId, q, role, status, limit = 20, cursor } = options;
  const fields: string[] = [];
  if (!isMemberIdentifier(orgId)) fields.push("orgId");
  if (q !== undefined && (typeof q !== "string" || [...q].length > 100)) fields.push("q");
  if (role !== undefined && !isMemberRole(role)) fields.push("role");
  if (status !== undefined && !isMemberStatus(status)) fields.push("status");
  if (!Number.isSafeInteger(limit) || limit < 1 || limit > 100) fields.push("limit");
  if (cursor !== undefined && !isMemberCursor(cursor)) fields.push("cursor");
  if (fields.length > 0) {
    const fieldErrors: readonly MemberFieldError[] = fields.map((field) => ({
      field,
      code: "VALIDATION_FAILED",
      message: memberFieldMessage(field),
    }));
    throw new MemberError("成员查询参数无效，请核对标出的字段。", {
      kind: "input",
      code: "VALIDATION_FAILED",
      fieldErrors,
    });
  }
  const query = new URLSearchParams({ limit: String(limit) });
  if (q !== undefined) query.set("q", q);
  if (role !== undefined) query.set("role", role);
  if (status !== undefined) query.set("status", status);
  if (cursor !== undefined) query.set("cursor", cursor);
  return query;
}

export async function readMemberPage(
  options: MemberPageOptions,
  signal?: AbortSignal,
): Promise<MemberPageResponse> {
  const query = queryOptions(options);
  const selected: MemberPageOptions = { ...options };
  const reply = await memberRequest(selected.orgId, query, signal);
  if (!matchesMemberPage(reply, selected)) {
    throw new MemberError("成员响应的机构、筛选、顺序或分页范围不一致，请从第一页重新读取。", {
      status: 200,
      kind: "contract",
      requestId: reply.meta.requestId,
    });
  }
  return reply;
}
