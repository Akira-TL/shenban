import type { IdentityResponse } from "../../../../account/contracts.ts";
import type {
  ApiMeta,
  Consent,
  ConsentContext,
  ConsentPurpose,
  RevokedConsent,
} from "../../../../consents/contracts.ts";
import type { FamilyScope } from "../../../flow/state.ts";
import { initialState } from "../../../flow/state.ts";
import type { Child, FamilyPageState } from "../../../view/contracts.ts";
import type { ConsentHost } from "../contracts.ts";

export const ids = {
  actor: "11111111-1111-4111-8111-111111111111",
  child: "22222222-2222-4222-8222-222222222222",
  session: "33333333-3333-4333-8333-333333333333",
  relation: "44444444-4444-4444-8444-444444444444",
  consent: "55555555-5555-4555-8555-555555555555",
  request: "66666666-6666-4666-8666-666666666666",
  other: "77777777-7777-4777-8777-777777777777",
  document: "88888888-8888-4888-8888-888888888888",
  job: "99999999-9999-4999-8999-999999999999",
};

export const scope: FamilyScope = {
  userId: ids.actor,
  childId: ids.child,
  sessionId: ids.session,
  relationshipId: ids.relation,
  relationshipRevision: 1,
  generation: 1,
};
export const child: Child = {
  childId: ids.child,
  ownerFamilyId: ids.relation,
  nickname: "合成小星",
  birthDate: null,
  ageYears: 8,
  gender: "undisclosed",
  avatarAssetId: null,
  status: "active",
  revision: 1,
  createdAt: "2026-12-01T07:00:00Z",
  updatedAt: "2026-12-01T07:00:00Z",
  createdBy: ids.actor,
  dataOrigin: "synthetic",
  capabilities: [],
};
export const identity: IdentityResponse = {
  data: {
    userId: ids.actor,
    identityProvider: "local_research",
    identitySubject: ids.actor,
    displayName: "合成监护人",
    status: "active",
    verifiedAt: null,
    roles: ["guardian"],
    memberships: [],
    guardianChildIds: [ids.child],
    capabilities: [],
  },
  meta: {
    requestId: ids.request,
    serverTime: "2026-12-01T08:01:00Z",
    sessionId: ids.session,
    sessionExpiresAt: "2026-12-01T12:00:00Z",
    csrfToken: "controlled-session-csrf",
  },
};

export function consent(purpose: ConsentPurpose = "service"): Consent {
  return {
    consentId: ids.consent,
    childId: ids.child,
    guardianId: ids.actor,
    purpose,
    policyVersion: "policy-v1",
    evidenceRef: "trusted-confirmation-ref",
    grantedAt: "2026-12-01T08:00:00Z",
    expiresAt: null,
    revokedAt: null,
    revision: 1,
    createdAt: "2026-12-01T08:00:00Z",
    updatedAt: "2026-12-01T08:00:00Z",
    createdBy: ids.actor,
    dataOrigin: "synthetic",
  };
}

export function revoked(purpose: ConsentPurpose = "service"): RevokedConsent {
  return {
    ...consent(purpose),
    revokedAt: "2026-12-01T08:00:30Z",
    updatedAt: "2026-12-01T08:00:30Z",
    revision: 2,
    impactJobId: ids.job,
  };
}

export const meta: ApiMeta = {
  requestId: ids.request,
  serverTime: "2026-12-01T08:01:00Z",
  revision: null,
  operationId: null,
  nextCursor: null,
  hasMore: false,
};

export function context(
  purpose: ConsentPurpose,
  current: Consent | null = null,
  available = true,
): ConsentContext {
  return {
    childId: ids.child,
    currentConsent: current,
    currentRevision: current ? 1 : 0,
    purpose,
    available,
    policyVersion: "policy-v1",
    dataOrigin: "synthetic",
    provisional: true,
    approvalRef: null,
    approvedAt: null,
    reason: available ? null : "本次用途尚未开放",
    documents: [
      {
        documentId: ids.document,
        title: "完整用途说明",
        text: "完整第一段\n完整第二段\n撤回与保留说明",
      },
    ],
  };
}

export function reply(
  data: unknown,
  revision: number | null = null,
  operationId: string | null = null,
  status = 200,
): Response {
  return Response.json(
    { data, meta: { ...meta, revision, operationId } },
    { status, headers: { "X-Request-ID": ids.request } },
  );
}

export function denied(status: 401 | 403 | 404 | 409): Response {
  return Response.json(
    {
      error: {
        code:
          status === 401
            ? "SESSION_EXPIRED"
            : status === 404
              ? "RESOURCE_NOT_FOUND"
              : "GRANT_DENIED",
        message: "本次用途或本人证据尚未获准",
        fieldErrors: [],
        retryable: false,
        currentRevision: null,
        requestId: ids.request,
      },
    },
    { status, headers: { "X-Request-ID": ids.request } },
  );
}

export class MemoryStorage implements Storage {
  private readonly items = new Map<string, string>();
  failWrite = false;
  failRead = false;
  get length(): number {
    return this.items.size;
  }
  clear(): void {
    this.items.clear();
  }
  key(index: number): string | null {
    return [...this.items.keys()][index] ?? null;
  }
  getItem(key: string): string | null {
    if (this.failRead) throw new Error("读取受限");
    return this.items.get(key) ?? null;
  }
  setItem(key: string, value: string): void {
    if (this.failWrite) throw new Error("写入受限");
    this.items.set(key, value);
  }
  removeItem(key: string): void {
    this.items.delete(key);
  }
}

export class Host implements ConsentHost {
  state: FamilyPageState = {
    ...initialState(),
    selectedChild: child,
    canManage: true,
    phase: "ready",
  };
  session: IdentityResponse | null = identity;
  currentConsents: readonly Consent[] = [];
  timezone = "Asia/Shanghai";
  point: FamilyScope = scope;
  enabled = true;
  rejected = 0;
  refreshes = 0;
  validations = 0;
  nextConsents: readonly Consent[] = [];
  check: () => Promise<boolean> = async () => true;
  scope(): FamilyScope | null {
    return this.enabled ? this.point : null;
  }
  matches(value: FamilyScope): boolean {
    return (
      this.enabled &&
      value.userId === this.point.userId &&
      value.childId === this.point.childId &&
      value.sessionId === this.point.sessionId &&
      value.generation === this.point.generation &&
      value.relationshipId === this.point.relationshipId &&
      value.relationshipRevision === this.point.relationshipRevision
    );
  }
  now(): number {
    return Date.parse("2026-12-01T08:01:00Z");
  }
  activeConsent(value: Consent): boolean {
    return (
      value.revokedAt === null &&
      Date.parse(value.grantedAt) <= this.now() &&
      (value.expiresAt === null || Date.parse(value.expiresAt) > this.now())
    );
  }
  patch(update: Partial<FamilyPageState>): void {
    this.state = { ...this.state, ...update };
  }
  observe(_value: string): void {}
  reject(_error: unknown): void {
    this.rejected++;
    this.enabled = false;
    this.session = null;
  }
  async revalidate(): Promise<boolean> {
    this.validations++;
    const allowed = await this.check();
    if (!allowed) this.reject(new Error("当前主监护已失效"));
    return allowed;
  }
  async refreshConsents(): Promise<void> {
    this.refreshes++;
    this.point = { ...this.point, generation: this.point.generation + 1 };
    this.currentConsents = this.nextConsents;
  }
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
