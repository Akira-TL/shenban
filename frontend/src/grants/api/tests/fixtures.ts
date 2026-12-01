import type {
  EmptyGrantMeta,
  GrantConfiguration,
  GrantContextReply,
  GrantOperationReply,
  GrantPolicy,
  GrantReadReply,
  GrantTarget,
  GrantView,
  GrantWriteReply,
  SaveGrantOptions,
} from "../index.ts";

export function id(value: number): string {
  return `00000000-0000-4000-8000-${String(value).padStart(12, "0")}`;
}

export const ids = {
  child: id(1),
  subject: id(2),
  org: id(3),
  guardian: id(4),
  grant: id(5),
  consent: id(6),
  membership: id(7),
  operation: id(8),
  request: id(9),
  other: id(10),
  voiceConsent: id(11),
  adaptationConsent: id(12),
  modelConsent: id(13),
};

export const target: GrantTarget = {
  childId: ids.child,
  subjectType: "person",
  subjectId: ids.subject,
  orgId: ids.org,
  expectedGuardianId: ids.guardian,
};

export const configuration: GrantConfiguration = {
  scopes: ["report.read", "plan.read"],
  purposes: ["service"],
  consentId: ids.consent,
  purposeConsents: [{ purpose: "service", consentId: ids.consent, policyVersion: "service-v1" }],
  expiresAt: "2027-01-01T00:00:00Z",
  orgId: ids.org,
};

export const configured: GrantView = {
  ...configuration,
  grantId: ids.grant,
  childId: ids.child,
  guardianId: ids.guardian,
  subjectType: "person",
  subjectId: ids.subject,
  subject: {
    subjectType: "person",
    subjectId: ids.subject,
    displayName: "虚构康复师",
    orgId: ids.org,
    organizationName: "虚构机构",
    role: "therapist",
    membershipId: ids.membership,
    membershipRevision: 2,
  },
  authorization: null,
  status: "configured",
  effectiveStatus: "configured",
  effectiveScopes: [],
  effectivePurposes: [],
  needsConfirmation: true,
  revision: 1,
  grantVersion: 1,
  policyVersion: "grant-policy-v1",
  createdAt: "2026-12-01T07:00:00.123456Z",
  updatedAt: "2026-12-01T07:00:00.123456Z",
  dataOrigin: "synthetic",
};

export const active: GrantView = {
  ...configured,
  authorization: configuration,
  status: "active",
  effectiveStatus: "active",
  effectiveScopes: configuration.scopes,
  effectivePurposes: configuration.purposes,
  needsConfirmation: false,
  revision: 2,
  grantVersion: 2,
  updatedAt: "2026-12-01T07:01:00.123456Z",
};

export const pending: GrantView = {
  ...active,
  scopes: [...configuration.scopes, "audio.read"],
  purposes: ["service", "model_improvement"],
  purposeConsents: [
    ...configuration.purposeConsents,
    { purpose: "model_improvement", consentId: ids.modelConsent, policyVersion: "model-v3" },
  ],
  expiresAt: "2027-06-01T00:00:00Z",
  needsConfirmation: true,
  revision: 3,
  grantVersion: 3,
  updatedAt: "2026-12-01T07:02:00.123456Z",
};

export const policy: GrantPolicy = {
  available: true,
  subject: configured.subject,
  dataOrigin: "synthetic",
  policyVersion: "grant-policy-v1",
  provisional: true,
  approvalRef: null,
  approvedAt: null,
  validUntil: "2026-12-01T12:00:00Z",
  scopes: ["report.read", "plan.read", "plan.write", "progress.read", "audio.read"],
  purposes: ["service", "recognition_adaptation", "voice_synthesis", "model_improvement"],
  roles: [
    {
      role: "therapist",
      scopes: ["report.read", "plan.read", "plan.write", "progress.read", "audio.read"],
    },
    { role: "teacher", scopes: ["report.read", "plan.read", "progress.read"] },
  ],
  reason: null,
};

export const metadata: EmptyGrantMeta = {
  requestId: ids.request,
  serverTime: "2026-12-01T08:00:00.234567Z",
  revision: null,
  operationId: null,
  nextCursor: null,
  hasMore: false,
};

export const contextReply: GrantContextReply = {
  data: { policy, currentGrant: configured },
  meta: metadata,
};

export function readReply(value: GrantView = configured): GrantReadReply {
  return { data: value, meta: { ...metadata, revision: value.revision } };
}

export function writeReply(value: GrantView = configured): GrantWriteReply {
  return {
    data: value,
    meta: { ...metadata, revision: value.revision, operationId: ids.operation },
  };
}

export function operationReply(value: GrantView = configured): GrantOperationReply {
  return {
    data: { operationId: ids.operation, childId: ids.child, status: "completed", result: value },
    meta: metadata,
  };
}

export const saveOptions: SaveGrantOptions = {
  ...target,
  idempotencyKey: ids.operation,
  csrfToken: "test-only-session-csrf",
  body: {
    subjectType: "person",
    scopes: configuration.scopes,
    purposes: configuration.purposes,
    consentId: ids.consent,
    expiresAt: configuration.expiresAt,
    status: "configured",
    expectedRevision: 0,
    orgId: ids.org,
  },
};

export function response(value: unknown, init: ResponseInit = {}): Response {
  const headers = new Headers(init.headers);
  if (!headers.has("X-Request-ID")) headers.set("X-Request-ID", ids.request);
  return Response.json(value, { ...init, headers });
}

export function deferredResponse() {
  let resolve: (response: Response) => void = () => {
    throw new Error("等待对象未初始化");
  };
  const promise = new Promise<Response>((accept) => {
    resolve = accept;
  });
  return { promise, resolve };
}
