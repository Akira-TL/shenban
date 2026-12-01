import type { IdentityResponse } from "../../account/contracts.ts";
import type { Child, FamilyPageState } from "../view/contracts.ts";
import type { FamilySlice } from "./readers.ts";
import { avatarsForChildren, failureMessage, initialState, viewSession } from "./state.ts";

export function familySliceState(
  slice: FamilySlice,
  session: IdentityResponse,
  children: readonly Child[],
  now: number,
): Partial<FamilyPageState> {
  const childId = slice.child.childId;
  const service = slice.currentConsents.some(
    (item) =>
      item.purpose === "service" &&
      item.revokedAt === null &&
      Date.parse(item.grantedAt) <= now &&
      (item.expiresAt === null || Date.parse(item.expiresAt) > now),
  );
  const grantItems = slice.grantPage?.data ?? [];
  const consentItems = slice.consentPage?.data ?? [];
  return {
    phase: "ready",
    timezone: slice.management.timezone,
    session: viewSession(session),
    selectedChild: slice.child,
    canManage: true,
    avatars: avatarsForChildren([...children, slice.child]),
    family: {
      ...initialState().family,
      childId,
      primaryGuardian: {
        childId,
        identity: { userId: session.data.userId, displayName: session.data.displayName },
        relationshipId: slice.management.relationshipId,
        relationshipVerified: slice.management.relationshipVerified,
      },
    },
    grants: {
      phase: slice.grantPage ? (grantItems.length ? "ready" : "empty") : "error",
      items: grantItems,
      hasMore: slice.grantPage?.meta.hasMore ?? false,
      loadingMore: false,
      error: slice.grantError ? failureMessage(slice.grantError) : null,
    },
    consents: {
      phase: slice.consentPage ? (consentItems.length ? "ready" : "empty") : "error",
      items: consentItems,
      hasMore: slice.consentPage?.meta.hasMore ?? false,
      loadingMore: false,
      error: slice.consentError ? failureMessage(slice.consentError) : null,
    },
    consentActions: {
      currentConsentIds: slice.currentConsents.map((item) => item.consentId),
      creatablePurposes: slice.currentConsentError
        ? []
        : ["service", "recognition_adaptation", "voice_synthesis", "model_improvement"],
      canRevoke: !slice.currentConsentError,
      canReadDocuments: true,
    },
    newGrantEntry: {
      enabled: service,
      unavailableReason: service
        ? null
        : slice.currentConsentError
          ? "当前用途同意尚未核对，请重新读取后再配置授权。"
          : "请先核对这位儿童的必要服务同意。",
    },
  };
}
