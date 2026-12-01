import type { TestContext } from "node:test";
import {
  Host,
  MemoryStorage,
  child,
  ids,
  meta,
  scope,
} from "../../controller/consents/tests/fixtures.ts";
import type {
  FamilyInvitation,
  FamilyInvitationBinding,
} from "../../family-invitations/contracts.ts";
import { id, invitation as template } from "../../family-invitations/fixtures.ts";
import type { FamilyMember } from "../../family-members/contracts.ts";
import { RevocationFlow } from "../flow.ts";
import type { FamilyResource, PendingRevocation } from "../model.ts";
import { idOf, kindOf } from "../model.ts";

export { Host, ids, scope };
export const binding: FamilyInvitationBinding = {
  childId: child.childId,
  familyId: child.ownerFamilyId,
  guardianId: scope.userId,
  relationshipId: scope.relationshipId,
  relationshipRevision: scope.relationshipRevision,
  timezone: "Asia/Shanghai",
  dataOrigin: child.dataOrigin,
};
export const invitation: FamilyInvitation = {
  ...template,
  childId: child.childId,
  familyId: child.ownerFamilyId,
  inviterId: scope.userId,
  createdBy: scope.userId,
};
export const member: FamilyMember = {
  relationshipId: id(7),
  childId: child.childId,
  guardianId: id(8),
  displayName: "测试共同监护人",
  accountStatus: "active",
  role: "co_guardian",
  relationshipStatus: "verified",
  verifiedAt: template.createdAt,
  archivedAt: null,
  revision: 1,
  createdAt: template.createdAt,
  updatedAt: template.createdAt,
  createdBy: scope.userId,
  dataOrigin: child.dataOrigin,
};
export const afterMember: FamilyMember = {
  ...member,
  relationshipStatus: "revoked",
  revision: 2,
  updatedAt: "2026-12-01T08:00:30Z",
};
export const afterInvitation: FamilyInvitation = {
  ...invitation,
  status: "revoked",
  effectiveStatus: "revoked",
  revision: 2,
  updatedAt: afterMember.updatedAt,
};
export const now = Date.parse(meta.serverTime);

export function original(target: FamilyResource): PendingRevocation {
  return {
    kind: kindOf(target),
    targetId: idOf(target),
    expectedRevision: target.revision,
    operationId: id(9),
  };
}

export function reply(
  data: unknown,
  revision: number | null,
  operationId: string | null = null,
): Response {
  return Response.json(
    { data, meta: { ...meta, revision, operationId } },
    { headers: { "X-Request-ID": ids.request } },
  );
}

export function page(items: readonly FamilyMember[], cursor: string | null = null): Response {
  return Response.json({
    data: items,
    meta: { ...meta, nextCursor: cursor, hasMore: cursor !== null },
  });
}

export function operation(entry: PendingRevocation, result: FamilyResource): Response {
  return reply(
    { operationId: entry.operationId, childId: scope.childId, status: "completed", result },
    result.revision,
    entry.operationId,
  );
}

export function failure(
  status: number,
  code: string,
  currentRevision: number | null = null,
): Response {
  return Response.json(
    {
      error: {
        requestId: ids.request,
        retryable: false,
        message: "测试响应",
        code,
        fieldErrors: [],
        currentRevision,
      },
    },
    { status },
  );
}

export function setup(t: TestContext) {
  const storage = new MemoryStorage();
  const previous = Object.getOwnPropertyDescriptor(globalThis, "sessionStorage");
  Object.defineProperty(globalThis, "sessionStorage", { configurable: true, value: storage });
  t.after(() => {
    if (previous) Object.defineProperty(globalThis, "sessionStorage", previous);
    else Reflect.deleteProperty(globalThis, "sessionStorage");
  });
  const host = new Host();
  let reloads = 0;
  const fresh = () =>
    new RevocationFlow(
      host,
      async () => {
        reloads++;
      },
      () => {},
    );
  return { host, flow: fresh(), storage, fresh, reloads: () => reloads };
}

export function confirm(flow: RevocationFlow, target: FamilyResource): void {
  flow.open(target);
  const form = flow.state;
  if (!form) throw new Error("未能打开受控测试表单");
  form.reason = "  本次测试的私有原因  ";
  form.confirmed = true;
}

export function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((accept) => {
    resolve = accept;
  });
  return { resolve, promise };
}
