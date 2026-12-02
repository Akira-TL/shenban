import type { EmptyGrantMeta, GrantReadMeta } from "../grants/api/contracts.ts";
import { GrantError } from "../grants/api/errors.ts";
import { readRequest } from "../grants/api/http.ts";
import { isEmptyGrantMeta, isGrantReadMeta } from "../grants/api/metadata.ts";
import { sameId } from "../grants/api/primitives.ts";
import { isObject, isPositiveInteger, isUuid } from "../member-invitations/primitives.ts";

interface ProfileReply {
  readonly childId: string;
  readonly profileId: string;
  readonly version: number;
  readonly revision: number;
  readonly status: "ready" | "disabled" | "revoked";
  readonly active: boolean;
  readonly activeVersion?: number | null;
}

interface CollectionProfile {
  readonly profileId: string;
  readonly version: number;
  readonly status: ProfileReply["status"];
  readonly activeVersion: number | null;
}

export type ProfileState =
  | { readonly status: "active" | "disabled" | "candidate"; readonly version: number }
  | { readonly status: "missing" | "unavailable" };

function isProfileReply(value: unknown): value is ProfileReply | null {
  if (value === null) return true;
  if (!isObject(value)) return false;
  const profile: Partial<Record<keyof ProfileReply, unknown>> = value;
  const { childId, profileId, version, revision, status, active, activeVersion } = profile;
  return (
    isUuid(childId) &&
    isUuid(profileId) &&
    isPositiveInteger(version) &&
    isPositiveInteger(revision) &&
    (status === "ready" || status === "disabled" || status === "revoked") &&
    typeof active === "boolean" &&
    (!active || status === "ready") &&
    (activeVersion === undefined ||
      ((activeVersion === null || (isPositiveInteger(activeVersion) && activeVersion <= version)) &&
        active === (activeVersion === version)))
  );
}

export async function readCollectionProfile(
  childId: string,
  signal: AbortSignal,
): Promise<CollectionProfile | null> {
  const { data, meta } = await readRequest(
    `/children/${encodeURIComponent(childId)}/recognition-profile`,
    isProfileReply,
    (value): value is EmptyGrantMeta | GrantReadMeta =>
      isEmptyGrantMeta(value) || isGrantReadMeta(value),
    signal,
  );
  if (meta.revision !== (data?.revision ?? null) || (data && !sameId(data.childId, childId)))
    throw new GrantError("当前儿童的档案资料无法核对，请重新读取。", {
      kind: "contract",
      requestId: meta.requestId,
    });
  return data
    ? {
        profileId: data.profileId,
        version: data.version,
        status: data.status,
        activeVersion: data.activeVersion ?? (data.active ? data.version : null),
      }
    : null;
}

export function profileState(profile: CollectionProfile | null): ProfileState {
  if (!profile) return { status: "missing" };
  if (profile.status === "revoked") return { status: "unavailable" };
  if (profile.activeVersion !== null) return { status: "active", version: profile.activeVersion };
  return {
    status: profile.status === "disabled" ? "disabled" : "candidate",
    version: profile.version,
  };
}
