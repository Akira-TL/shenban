import type { Identity, IdentityResponse } from "../account/contracts.ts";
import type { AcceptMemberInvitationBody } from "../member-invitations/contracts.ts";
import type { AcceptanceReceipt } from "./receipt.ts";

export interface AcceptanceDraft {
  invitationId: string;
  token: string;
  proof: string;
  confirmed: boolean;
}

export interface ActorKey {
  readonly userId: string;
  readonly provider: string;
  readonly subject: string;
}

export interface AcceptanceReference {
  readonly operationId: string;
  readonly invitationId: string;
}

export interface AcceptanceAttempt extends AcceptanceReference {
  readonly actor: ActorKey;
  readonly body: AcceptMemberInvitationBody;
  sent: boolean;
  uncertain: boolean;
}

export interface AcceptanceNotice {
  readonly tone: "info" | "error" | "success";
  readonly message: string;
}

export interface AcceptanceState {
  phase:
    | "loading"
    | "ready"
    | "submitting"
    | "unknown"
    | "retryable"
    | "accepted"
    | "signedOut"
    | "restricted"
    | "error";
  session: IdentityResponse | null;
  draft: AcceptanceDraft;
  notice: AcceptanceNotice | null;
  result: AcceptanceReceipt | null;
  reference: AcceptanceReference | null;
  canRetry: boolean;
}

export function actorKey(identity: Identity): ActorKey {
  return {
    userId: identity.userId,
    provider: identity.identityProvider,
    subject: identity.identitySubject,
  };
}

export function sameActor(left: ActorKey, right: ActorKey): boolean {
  return (
    left.userId === right.userId &&
    left.provider === right.provider &&
    left.subject === right.subject
  );
}

export function emptyDraft(): AcceptanceDraft {
  return { invitationId: "", token: "", proof: "", confirmed: false };
}

export function isInvitationId(value: string): boolean {
  return /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value);
}

export function isInvitationToken(value: string): boolean {
  return /^[A-Za-z0-9_-]{32,128}$/.test(value);
}
