import type { FamilyInvitationBinding } from "../family-invitations/contracts.ts";
import { readFamilyInvitation } from "../family-invitations/client.ts";
import { readFamilyMembersPage } from "../family-members/client.ts";
import { sameId } from "../api/primitives.ts";
import { invalidReceipt } from "./client.ts";
import { belongs } from "./model.ts";
import type { FamilyResource, PendingRevocation } from "./model.ts";

export async function readCurrent(
  binding: FamilyInvitationBinding,
  pending: PendingRevocation,
  minimumRevision: number,
): Promise<{ readonly target: FamilyResource; readonly serverTime: string }> {
  if (pending.kind === "invitation") {
    const reply = await readFamilyInvitation({
      ...binding,
      invitationId: pending.targetId,
      minimumRevision,
    });
    return { target: reply.data, serverTime: reply.meta.serverTime };
  }
  const visited = new Set<string>();
  let cursor: string | undefined;
  do {
    const reply = await readFamilyMembersPage({
      childId: binding.childId,
      primaryGuardianId: binding.guardianId,
      relationshipId: binding.relationshipId,
      relationshipRevision: binding.relationshipRevision,
      dataOrigin: binding.dataOrigin,
      includeHistory: true,
      limit: 100,
      cursor,
      signal: binding.signal,
    });
    const target = reply.data.find((item) => sameId(item.relationshipId, pending.targetId));
    if (target) {
      if (!belongs(target, binding) || target.revision < minimumRevision)
        throw invalidReceipt(reply.meta.requestId);
      return { target, serverTime: reply.meta.serverTime };
    }
    cursor = reply.meta.nextCursor ?? undefined;
    if (cursor && visited.has(cursor)) throw invalidReceipt(reply.meta.requestId);
    if (cursor) visited.add(cursor);
  } while (cursor);
  throw new Error("当前孩子的关系记录中未查到这项共同监护关系。");
}
