import type { FamilyMembersQuery, FamilyMembersReply } from "./contracts.ts";
import { GrantError } from "../api/errors.ts";
import { readRequest } from "../api/http.ts";
import { isGrantPageMeta } from "../api/metadata.ts";
import {
  isCursor,
  isOrigin,
  isPositiveInteger,
  isUuid,
  noLaterThan,
  onlyKeys,
  sameId,
} from "../api/primitives.ts";
import { isFamilyMembers } from "./guards.ts";

export async function readFamilyMembersPage(
  query: FamilyMembersQuery,
): Promise<FamilyMembersReply> {
  if (
    !onlyKeys(query, [
      "childId",
      "primaryGuardianId",
      "relationshipId",
      "relationshipRevision",
      "dataOrigin",
      "includeHistory",
      "limit",
      "cursor",
      "signal",
    ]) ||
    !isUuid(query.childId) ||
    !isUuid(query.primaryGuardianId) ||
    !isUuid(query.relationshipId) ||
    !isPositiveInteger(query.relationshipRevision) ||
    !isOrigin(query.dataOrigin) ||
    (query.includeHistory !== undefined && typeof query.includeHistory !== "boolean") ||
    (query.limit !== undefined &&
      (!Number.isSafeInteger(query.limit) || query.limit < 1 || query.limit > 100)) ||
    (query.cursor !== undefined && !isCursor(query.cursor)) ||
    (query.signal !== undefined && !(query.signal instanceof AbortSignal))
  )
    throw new GrantError("请核对家庭成员查询的孩子、主监护关联及分页条件。", { kind: "input" });
  const history = query.includeHistory ?? false;
  const limit = query.limit ?? 20;
  const parameters = new URLSearchParams({ includeHistory: String(history), limit: String(limit) });
  if (query.cursor !== undefined) parameters.set("cursor", query.cursor);
  const reply = await readRequest(
    `/children/${query.childId.toLowerCase()}/family-members?${parameters}`,
    isFamilyMembers,
    isGrantPageMeta,
    query.signal,
  );
  if (
    reply.data.length > limit ||
    (reply.meta.hasMore && (!reply.data.length || reply.meta.nextCursor === query.cursor)) ||
    reply.data.some((item) => {
      if (
        !sameId(item.childId, query.childId) ||
        item.dataOrigin !== query.dataOrigin ||
        !noLaterThan(item.updatedAt, reply.meta.serverTime) ||
        (item.verifiedAt !== null && !noLaterThan(item.verifiedAt, reply.meta.serverTime)) ||
        (!history &&
          (item.relationshipStatus !== "verified" ||
            item.verifiedAt === null ||
            item.archivedAt !== null))
      )
        return true;
      const current = sameId(item.relationshipId, query.relationshipId);
      if (
        current ||
        (!history && (item.role === "primary" || sameId(item.guardianId, query.primaryGuardianId)))
      )
        return (
          !current ||
          item.role !== "primary" ||
          !sameId(item.guardianId, query.primaryGuardianId) ||
          item.revision !== query.relationshipRevision
        );
      return false;
    })
  )
    throw new GrantError("家庭成员响应与当前孩子或主监护事实不一致，请重新读取。", {
      kind: "contract",
      requestId: reply.meta.requestId,
    });
  return reply;
}
