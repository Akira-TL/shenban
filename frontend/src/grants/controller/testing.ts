import type { TestContext } from "node:test";
import type { IdentityResponse } from "../../account/contracts.ts";
import type { Child } from "../../children/contracts.ts";
import type { Consent } from "../../consents/contracts.ts";
import { id, ids, metadata, response } from "../api/tests/fixtures.ts";
import type { ManagementFacts } from "../flow/readers.ts";
import { FamilyWorkspace } from "../flow/workspace.ts";

export class MemoryStorage {
  private readonly values = new Map<string, string>();
  failWrite = false;
  get length(): number {
    return this.values.size;
  }
  getItem(key: string): string | null {
    return this.values.get(key) ?? null;
  }
  setItem(key: string, value: string): void {
    if (this.failWrite) throw new Error("受控存储不可用");
    this.values.set(key, value);
  }
  removeItem(key: string): void {
    this.values.delete(key);
  }
  clear(): void {
    this.values.clear();
  }
  key(index: number): string | null {
    return [...this.values.keys()][index] ?? null;
  }
}

export const identity: IdentityResponse = {
  data: {
    userId: ids.guardian,
    identityProvider: "local_research",
    identitySubject: ids.guardian,
    displayName: "测试监护",
    status: "active",
    verifiedAt: null,
    roles: ["guardian"],
    memberships: [],
    guardianChildIds: [ids.child, ids.other],
    capabilities: ["guardian.workspace"],
  },
  meta: {
    requestId: ids.request,
    sessionId: id(20),
    csrfToken: "test-only-session-csrf-not-persisted",
    serverTime: metadata.serverTime,
    sessionExpiresAt: "2027-01-01T00:00:00Z",
  },
};

export function child(childId = ids.child): Child {
  return {
    childId,
    ownerFamilyId: id(21),
    nickname: childId === ids.child ? "测试甲" : "测试乙",
    birthDate: null,
    ageYears: 6,
    gender: "undisclosed",
    avatarAssetId: null,
    status: "active",
    revision: 1,
    createdAt: "2026-12-01T07:00:00Z",
    updatedAt: "2026-12-01T07:00:00Z",
    createdBy: ids.guardian,
    dataOrigin: "synthetic",
    capabilities: [],
  };
}

export function management(childId = ids.child): ManagementFacts {
  return {
    childId,
    guardianId: ids.guardian,
    relationshipId: childId === ids.child ? id(22) : id(23),
    relationshipRevision: 1,
    relationshipRole: "primary",
    relationshipVerified: true,
    timezone: "Asia/Shanghai",
    dataOrigin: "synthetic",
  };
}

export function consent(childId = ids.child): Consent {
  return {
    consentId: ids.consent,
    childId,
    guardianId: ids.guardian,
    purpose: "service",
    policyVersion: "service-v1",
    evidenceRef: id(24),
    grantedAt: "2026-12-01T07:00:00Z",
    expiresAt: null,
    revokedAt: null,
    revision: 1,
    createdAt: "2026-12-01T07:00:00Z",
    updatedAt: "2026-12-01T07:00:00Z",
    createdBy: ids.guardian,
    dataOrigin: "synthetic",
  };
}

export function errorResponse(status: number): Response {
  return response(
    {
      error: {
        code:
          status === 401
            ? "SESSION_EXPIRED"
            : status === 404
              ? "RESOURCE_NOT_FOUND"
              : "SERVICE_UNAVAILABLE",
        message: "受控网络边界",
        fieldErrors: [],
        retryable: false,
        requestId: ids.request,
      },
    },
    { status },
  );
}

export function pathOf(input: string | URL | Request): string {
  return new URL(input instanceof Request ? input.url : String(input), "http://localhost").pathname;
}

export function defaultResponse(input: string | URL | Request): Response {
  const path = pathOf(input);
  if (path === "/api/v1/me") return response(identity);
  if (path === "/api/v1/children")
    return response({ data: [child(), child(ids.other)], meta: metadata });
  for (const value of [ids.child, ids.other]) {
    if (path === `/api/v1/children/${value}`)
      return response({ data: child(value), meta: { ...metadata, revision: 1 } });
    if (path === `/api/v1/children/${value}/grant-management-context`)
      return response({ data: management(value), meta: metadata });
    if (path === `/api/v1/children/${value}/consents`)
      return response({ data: [consent(value)], meta: metadata });
    if (path === `/api/v1/children/${value}/grants`) return response({ data: [], meta: metadata });
  }
  return errorResponse(404);
}

export async function setupFamily(
  t: TestContext,
  fetcher: typeof fetch = async (input) => defaultResponse(input),
  invalidated: () => void = () => {},
): Promise<{ readonly workspace: FamilyWorkspace; readonly storage: MemoryStorage }> {
  const storage = new MemoryStorage();
  const originals = ["document", "window", "navigator", "localStorage", "location", "history"].map(
    (key) => ({
      key,
      descriptor: Object.getOwnPropertyDescriptor(globalThis, key),
    }),
  );
  Object.defineProperty(globalThis, "document", {
    configurable: true,
    value: { hidden: false, querySelectorAll: () => [] },
  });
  Object.defineProperty(globalThis, "window", { configurable: true, value: {} });
  Object.defineProperty(globalThis, "navigator", { configurable: true, value: { onLine: true } });
  Object.defineProperty(globalThis, "localStorage", { configurable: true, value: storage });
  const location = new URL(`http://localhost/family?childId=${ids.child}`);
  Object.defineProperty(globalThis, "location", { configurable: true, value: location });
  Object.defineProperty(globalThis, "history", {
    configurable: true,
    value: {
      replaceState(_data: unknown, _unused: string, value: string | URL | null): void {
        if (value !== null) location.href = new URL(value, location).href;
      },
    },
  });
  t.mock.method(globalThis, "fetch", fetcher);
  const workspace = new FamilyWorkspace(() => {}, invalidated, ids.child);
  t.after(() => {
    workspace.suspend();
    for (const original of originals) {
      if (original.descriptor) Object.defineProperty(globalThis, original.key, original.descriptor);
      else Reflect.deleteProperty(globalThis, original.key);
    }
  });
  await workspace.boot();
  return { workspace, storage };
}
