import type {
  Consent,
  ConsentContext,
  ConsentPolicySnapshot,
  ConsentPurpose,
} from "../../../consents/contracts.ts";
import type { FamilyScope } from "../../flow/state.ts";
import type { FamilyWorkspace } from "../../flow/workspace.ts";
import type { Child, ViewNotice } from "../../view/contracts.ts";

export type ConsentHost = Pick<
  FamilyWorkspace,
  | "session"
  | "state"
  | "scope"
  | "matches"
  | "revalidate"
  | "now"
  | "timezone"
  | "currentConsents"
  | "activeConsent"
  | "patch"
  | "reject"
  | "refreshConsents"
  | "observe"
>;

export interface ConsentPending {
  readonly actorId: string;
  readonly childId: string;
  readonly purpose: ConsentPurpose;
  readonly operationId: string;
  readonly consentId: string | null;
  readonly expectedRevision: number;
  readonly action: "create" | "revoke";
}

export interface ConsentForm {
  readonly scope: FamilyScope;
  readonly child: Child;
  readonly timezone: string;
  readonly action: "create" | "revoke";
  readonly purpose: ConsentPurpose;
  phase: "loading" | "ready" | "validating" | "submitting" | "querying" | "unknown" | "error";
  context: ConsentContext | null;
  snapshot: ConsentPolicySnapshot | null;
  consent: Consent | null;
  code: string;
  reason: string;
  expiresDate: string;
  confirmed: boolean;
  requiresReload: boolean;
  revokeVerified: boolean;
  notice: ViewNotice | null;
}

export interface ConsentBinding {
  readonly scope: FamilyScope;
  readonly dataOrigin: Child["dataOrigin"];
  readonly purpose: ConsentPurpose;
}

export type ConsentField = "code" | "reason" | "expiresDate" | "confirmed";

export interface RecoveryResult {
  readonly resolved: boolean;
  readonly message: string;
  readonly consentId?: string;
  readonly impactJobId?: string;
}
