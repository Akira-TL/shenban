import type { AuditDetail, AuditDetailResponse, AuditScope, AuditView } from "./contracts.ts";

export const ids = {
  org: "11111111-1111-4111-8111-111111111111",
  audit: "22222222-2222-4222-8222-222222222222",
  actor: "33333333-3333-4333-8333-333333333333",
  member: "44444444-4444-4444-8444-444444444444",
  operation: "55555555-5555-4555-8555-555555555555",
  request: "66666666-6666-4666-8666-666666666666",
  resource: "77777777-7777-4777-8777-777777777777",
  other: "88888888-8888-4888-8888-888888888888",
} as const;

export const event: AuditView = {
  auditId: ids.audit,
  actorId: ids.actor,
  orgId: ids.org,
  childId: null,
  resourceType: "membership",
  resourceId: ids.member,
  action: "membership.updated",
  diff: { fields: ["role", "resources", "actions", "expiresAt", "status"], revision: 3 },
  purpose: null,
  requestId: ids.request,
  serverTime: "2026-12-01T07:30:00.123456Z",
  result: "success",
};

export const change = {
  operationId: ids.operation,
  membershipId: ids.member,
  before: {
    role: "support",
    resourceIds: [ids.org, ids.resource],
    actions: ["members.read"],
    expiresAt: "2027-06-01T00:00:00Z",
    status: "active",
    revision: 2,
  },
  after: {
    role: "reviewer",
    resourceIds: [ids.org],
    actions: [],
    expiresAt: "2027-01-01T00:00:00Z",
    status: "suspended",
    revision: 3,
  },
  policyVersion: "test-policy-2026",
} as const;

export const detail: AuditDetail = { event, permissionChange: change };

export const reply: AuditDetailResponse = {
  data: detail,
  meta: {
    requestId: ids.request,
    serverTime: "2026-12-01T08:00:00.234567Z",
    revision: null,
    operationId: null,
    nextCursor: null,
    hasMore: false,
  },
};

export const scope: AuditScope = {
  orgId: ids.org,
  userId: ids.actor,
  sessionId: ids.other,
  identityProvider: "local_research",
  identitySubject: "audit-detail-test",
  membershipId: ids.member,
  membershipRevision: 1,
};

export function response(value: unknown = reply): Response {
  return Response.json(value, { headers: { "X-Request-ID": ids.request } });
}

export function failure(status: 401 | 403 | 404 | 503): Response {
  const codes = {
    401: "SESSION_EXPIRED",
    403: "GRANT_DENIED",
    404: "RESOURCE_NOT_FOUND",
    503: "SERVICE_UNAVAILABLE",
  } as const;
  return Response.json(
    {
      error: {
        code: codes[status],
        message: "测试拒绝",
        fieldErrors: [],
        retryable: status === 503,
        requestId: ids.request,
        currentRevision: null,
      },
    },
    { status, headers: { "X-Request-ID": ids.request } },
  );
}
