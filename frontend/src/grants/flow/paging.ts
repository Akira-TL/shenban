import { AccountError } from "../../account/api.ts";
import type { IdentityResponse } from "../../account/contracts.ts";
import { listChildren } from "../../children/api.ts";
import { readConsentPage } from "../../consents/api.ts";
import type { Consent } from "../../consents/contracts.ts";
import { readGrantPage } from "../api/index.ts";
import type { Child, CollectionState, GrantView } from "../view/contracts.ts";

export interface LoadedPage<T> {
  readonly collection: CollectionState<T>;
  readonly cursor: string | null;
  readonly serverTime: string;
}

function merge<T>(
  previous: CollectionState<T>,
  cursor: string | null,
  values: readonly T[],
  next: string | null,
  more: boolean,
  identifier: (value: T) => string,
): CollectionState<T> {
  const items = cursor ? [...previous.items] : [];
  const ids = new Set(items.map(identifier));
  if (values.some((item) => ids.has(identifier(item))))
    throw new Error("分页出现重复记录，请重新读取。");
  if (more && (!next || next === cursor)) throw new Error("继续读取位置无效，请重新读取。");
  items.push(...values);
  return {
    phase: items.length ? "ready" : "empty",
    items,
    hasMore: more,
    loadingMore: false,
    error: null,
  };
}

export async function childrenPage(
  session: IdentityResponse,
  previous: CollectionState<Child>,
  cursor: string | null,
  signal: AbortSignal,
): Promise<LoadedPage<Child>> {
  const reply = await listChildren("", cursor, signal);
  if (reply.data.some((child) => !session.data.guardianChildIds.includes(child.childId)))
    throw new AccountError("儿童列表与当前监护账号不一致，请重新读取账号。", 403);
  const next = reply.meta.nextCursor ?? null;
  return {
    collection: merge(
      previous,
      cursor,
      reply.data,
      next,
      reply.meta.hasMore,
      (item) => item.childId,
    ),
    cursor: next,
    serverTime: reply.meta.serverTime,
  };
}

export async function grantsPage(
  childId: string,
  guardianId: string,
  previous: CollectionState<GrantView>,
  cursor: string | null,
  signal: AbortSignal,
): Promise<LoadedPage<GrantView>> {
  const reply = await readGrantPage({
    childId,
    expectedGuardianId: guardianId,
    cursor: cursor ?? undefined,
    signal,
  });
  return {
    collection: merge(
      previous,
      cursor,
      reply.data,
      reply.meta.nextCursor,
      reply.meta.hasMore,
      (item) => item.grantId,
    ),
    cursor: reply.meta.nextCursor,
    serverTime: reply.meta.serverTime,
  };
}

export async function consentsPage(
  childId: string,
  guardianId: string,
  previous: CollectionState<Consent>,
  cursor: string,
  signal: AbortSignal,
): Promise<LoadedPage<Consent>> {
  const reply = await readConsentPage(childId, { includeHistory: true, cursor }, signal);
  if (reply.data.some((consent) => consent.guardianId !== guardianId))
    throw new AccountError("用途同意与当前监护账号不一致，请重新读取账号。", 403);
  return {
    collection: merge(
      previous,
      cursor,
      reply.data,
      reply.meta.nextCursor,
      reply.meta.hasMore,
      (item) => item.consentId,
    ),
    cursor: reply.meta.nextCursor,
    serverTime: reply.meta.serverTime,
  };
}
