import { AccountError } from "../../account/api.ts";
import { ChildrenError } from "../../children/api.ts";
import { isUuid } from "../../children/contracts.ts";
import { ConsentError } from "../../consents/api.ts";
import { GrantError } from "../api/index.ts";
import { MemberInvitationError } from "../../member-invitations/http.ts";
import type {
  AvatarPreview,
  Child,
  CollectionState,
  FamilyPageState,
  FamilyMember,
  ViewSession,
} from "../view/contracts.ts";
import type { IdentityResponse } from "../../account/contracts.ts";

export function viewSession(session: IdentityResponse): ViewSession {
  return {
    identity: {
      userId: session.data.userId,
      displayName: session.data.displayName,
      verifiedAt: session.data.verifiedAt,
      guardianChildIds: session.data.guardianChildIds,
    },
    meta: {
      sessionId: session.meta.sessionId,
      sessionExpiresAt: session.meta.sessionExpiresAt,
      serverTime: session.meta.serverTime,
    },
  };
}

export function avatarsForChildren(children: readonly Child[]): ReadonlyMap<string, AvatarPreview> {
  return new Map<string, AvatarPreview>(
    children.map((child) => [
      child.childId,
      {
        label: `${child.nickname}的头像`,
        previewUrl:
          child.avatarAssetId && isUuid(child.avatarAssetId)
            ? `/api/v1/assets/avatar/${encodeURIComponent(child.avatarAssetId)}`
            : "/assets/brand/companion.png",
      },
    ]),
  );
}

export function collection<T>(phase: CollectionState<T>["phase"] = "loading"): CollectionState<T> {
  return { phase, items: [], hasMore: false, loadingMore: false, error: null };
}

export interface FamilyScope {
  readonly userId: string;
  readonly sessionId: string;
  readonly childId: string;
  readonly generation: number;
  readonly relationshipId: string;
  readonly relationshipRevision: number;
}

export function initialState(): FamilyPageState {
  const available = { enabled: true, unavailableReason: null };
  const unavailable = { enabled: false, unavailableReason: "此家长入口尚未开放。" };
  return {
    phase: "loading",
    timezone: null,
    session: null,
    selectedChild: null,
    avatars: new Map(),
    children: collection(),
    grants: collection(),
    consents: collection(),
    family: {
      childId: null,
      primaryGuardian: null,
      members: collection<FamilyMember>("stale"),
      invitations: collection("stale"),
      canInvite: false,
      invitationUnavailableReason: "正在核对邀请资格…",
    },
    consentActions: {
      currentConsentIds: [],
      creatablePurposes: [],
      canRevoke: false,
      canReadDocuments: false,
    },
    newGrantEntry: { enabled: false, unavailableReason: "请先核对当前儿童和监护关系。" },
    navigation: {
      back: available,
      account: available,
      profile: available,
      home: unavailable,
      training: unavailable,
      reports: unavailable,
      messages: unavailable,
    },
    notice: null,
    busy: false,
    canManage: false,
  };
}

export function failureMessage(error: unknown): string {
  return error instanceof Error ? error.message : "资料读取未完成，请检查网络后重新读取。";
}

export function failureStatus(error: unknown): number {
  return error instanceof AccountError ||
    error instanceof MemberInvitationError ||
    error instanceof ChildrenError ||
    error instanceof ConsentError ||
    error instanceof GrantError
    ? error.status
    : 0;
}

export function accessFailure(error: unknown): boolean {
  return (
    [401, 403, 404].includes(failureStatus(error)) ||
    (error instanceof GrantError && error.kind === "contract")
  );
}
