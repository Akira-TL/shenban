import type { Identity, Notice, SessionMetadata } from "../../account/contracts.ts";
import type { AvatarSelection } from "../../avatars/types.ts";
import type { Child } from "../../children/contracts.ts";
import type { Consent, ConsentPolicySnapshot } from "../../consents/contracts.ts";
import type { FamilyMember as FamilyMemberRecord } from "../family-members/contracts.ts";
import type { FamilyInvitation } from "../family-invitations/contracts.ts";
import type {
  ConsentPurpose,
  GrantConfiguration,
  GrantContext,
  GrantFieldError,
  GrantScope,
  GrantView,
} from "../api/contracts.ts";

export type { Child, Consent, ConsentPurpose, GrantContext, GrantScope, GrantView };
export type { FamilyInvitation };
export type AvatarPreview = Pick<AvatarSelection, "label" | "previewUrl">;
export type ViewNotice = Pick<Notice, "tone" | "message">;
export type CollectionPhase = "loading" | "ready" | "empty" | "error" | "stale" | "forbidden";

export interface CollectionState<T> {
  readonly phase: CollectionPhase;
  readonly items: readonly T[];
  readonly hasMore: boolean;
  readonly loadingMore: boolean;
  readonly error: string | null;
}

export interface ViewSession {
  readonly identity: Pick<Identity, "userId" | "displayName" | "verifiedAt" | "guardianChildIds">;
  readonly meta: Pick<SessionMetadata, "sessionId" | "sessionExpiresAt" | "serverTime">;
}

export interface PrimaryGuardian {
  readonly childId: string;
  readonly identity: Pick<Identity, "userId" | "displayName">;
  readonly relationshipId: string;
  readonly relationshipVerified: true;
}

export type FamilyMember = FamilyMemberRecord;

export interface FamilyState {
  readonly childId: string | null;
  readonly primaryGuardian: PrimaryGuardian | null;
  readonly members: CollectionState<FamilyMember>;
  readonly invitations: CollectionState<FamilyInvitation>;
  readonly canInvite: boolean;
  readonly invitationUnavailableReason: string | null;
}

export type ParentDestination = "home" | "training" | "reports" | "messages" | "profile";

export interface ViewEntry {
  readonly enabled: boolean;
  readonly unavailableReason: string | null;
}

export interface FamilyNavigation {
  readonly back: ViewEntry;
  readonly account: ViewEntry;
  readonly home: ViewEntry;
  readonly training: ViewEntry;
  readonly reports: ViewEntry;
  readonly messages: ViewEntry;
  readonly profile: ViewEntry;
}

export interface ConsentActions {
  readonly currentConsentIds: readonly string[];
  readonly creatablePurposes: readonly ConsentPurpose[];
  readonly canRevoke: boolean;
  readonly canReadDocuments: boolean;
}

export interface FamilyPageState {
  readonly phase: "loading" | "ready" | "stale" | "signed-out" | "expired" | "forbidden" | "error";
  readonly session: ViewSession | null;
  readonly children: CollectionState<Child>;
  readonly selectedChild: Child | null;
  readonly timezone: string | null;
  readonly avatars: ReadonlyMap<string, AvatarPreview>;
  readonly family: FamilyState;
  readonly grants: CollectionState<GrantView>;
  readonly consents: CollectionState<Consent>;
  readonly consentActions: ConsentActions;
  readonly newGrantEntry: ViewEntry;
  readonly navigation: FamilyNavigation;
  readonly notice: ViewNotice | null;
  readonly busy: boolean;
  readonly canManage: boolean;
}

export interface RangeDraft {
  readonly scopes: readonly GrantScope[];
  readonly purposes: readonly ConsentPurpose[];
  readonly expiresDate: string;
  readonly confirmPlanWrite: boolean;
}

export interface RangeDialogState {
  readonly child: Child;
  readonly timezone: string;
  readonly context: GrantContext;
  readonly draft: RangeDraft;
  readonly minimumDate: string;
  readonly errors: readonly GrantFieldError[];
  readonly notice: ViewNotice | null;
  readonly busy: boolean;
  readonly canSave: boolean;
}

export interface ConfirmDialogState {
  readonly kind: "enable" | "revoke";
  readonly child: Child;
  readonly timezone: string;
  readonly grant: GrantView;
  readonly configuration: GrantConfiguration;
  readonly confirmed: boolean;
  readonly planWriteConfirmed: boolean;
  readonly assessmentWriteConfirmed: boolean;
  readonly notice: ViewNotice | null;
  readonly busy: boolean;
  readonly canConfirm: boolean;
}

export type ChildrenDialogState = Pick<
  FamilyPageState,
  "children" | "selectedChild" | "avatars" | "busy"
>;

export interface ConsentListDialogState {
  readonly child: Child;
  readonly timezone: string;
  readonly consents: CollectionState<Consent>;
  readonly actions: ConsentActions;
  readonly serverTime: string;
  readonly busy: boolean;
  readonly notice: ViewNotice | null;
}

export interface ConsentDocumentDialogState {
  readonly child: Child;
  readonly timezone: string;
  readonly phase: "loading" | "ready" | "error" | "forbidden";
  readonly snapshot: ConsentPolicySnapshot | null;
  readonly notice: ViewNotice | null;
}

export type FamilyAction =
  | "back"
  | "account"
  | "page-retry"
  | "notice-dismiss"
  | "children-open"
  | "children-select"
  | "children-retry"
  | "children-more"
  | "family-invite"
  | "family-invitation"
  | "family-invitations-more"
  | "family-invitations-refresh"
  | "family-invitation-recover"
  | "family-invitation-forget"
  | "family-invitation-copy"
  | "family-invitation-revoke"
  | "family-member-revoke"
  | "family-members-refresh"
  | "family-members-more"
  | "grants-refresh"
  | "grants-more"
  | "grant-add"
  | "grant-edit"
  | "grant-enable"
  | "grant-revoke"
  | "grant-scope"
  | "grant-purpose"
  | "grant-date"
  | "grant-plan-write"
  | "grant-save"
  | "grant-confirm-check"
  | "grant-confirm-plan-write"
  | "grant-confirm-assessment-write"
  | "grant-confirm-enable"
  | "grant-confirm-revoke"
  | "consents-open"
  | "consents-refresh"
  | "consents-more"
  | "consent-create"
  | "consent-document"
  | "consent-revoke"
  | "consent-document-retry"
  | "navigate"
  | "dialog-close";
