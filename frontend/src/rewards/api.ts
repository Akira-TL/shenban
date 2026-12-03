import { isErrorResponse } from "../account/contracts.ts";
import { WorkspaceError } from "../child-workspace/session.ts";
import { isUuid, sameId } from "../grants/api/primitives.ts";
import { object } from "../plans/contracts.ts";
import { boundChild, PracticeError } from "../practice/api/transport.ts";
import {
  isCelebration,
  isExchangeReceipt,
  isOutfit,
  isRewardData,
  quantity,
  sameSlots,
  type ExchangeInput,
  type OutfitInput,
} from "./models.ts";

export interface RewardScope {
  readonly childId: string;
  readonly sessionId: string;
  readonly csrf: string;
  readonly signal: AbortSignal;
}

export interface TrainingReward {
  readonly completionEventId: string;
  readonly status: "credited" | "pending" | "ineligible" | "daily_limit" | "unavailable";
  readonly ledgerEntryId: string | null;
  readonly stars: number | null;
  readonly growth: number | null;
}

function isTrainingReward(value: unknown): value is TrainingReward {
  if (!object(value) || !isUuid(value.completionEventId)) return false;
  if (value.status === "credited") {
    return isUuid(value.ledgerEntryId) && quantity(value.stars) && quantity(value.growth);
  }
  return (
    (value.status === "pending" ||
      value.status === "ineligible" ||
      value.status === "daily_limit" ||
      value.status === "unavailable") &&
    value.ledgerEntryId === null &&
    value.stars === null &&
    value.growth === null
  );
}

export class RewardError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly code?: string,
  ) {
    super(message);
  }
}

type Write = {
  readonly method: "POST" | "PUT";
  readonly body?: ExchangeInput | OutfitInput;
  readonly key?: string;
  readonly verifyOperation?: boolean;
};

function resource(scope: RewardScope): string {
  return `/api/v1/children/${encodeURIComponent(scope.childId)}`;
}

async function request<T>(
  scope: RewardScope,
  path: string,
  status: number,
  validate: (value: unknown) => value is T,
  write?: Write,
) {
  const signal = AbortSignal.any([scope.signal, AbortSignal.timeout(15000)]);
  const headers = new Headers({ Accept: "application/json" });
  if (write) {
    headers.set("X-CSRF-Token", scope.csrf);
    if (write.key) headers.set("Idempotency-Key", write.key);
    if (write.body) headers.set("Content-Type", "application/json");
  }
  const response = await fetch(resource(scope) + path, {
    method: write?.method ?? "GET",
    headers,
    ...(write?.body ? { body: JSON.stringify(write.body) } : {}),
    credentials: "same-origin",
    mode: "same-origin",
    redirect: "error",
    cache: "no-store",
    signal,
  });
  const reply: unknown = await response.json().catch(() => null);
  signal.throwIfAborted();
  if (response.status !== status) {
    const error = isErrorResponse(reply) ? reply.error : undefined;
    throw new RewardError(
      error?.message ?? "伙伴服务暂时不可用，请稍后重试。",
      response.status,
      error?.code,
    );
  }
  if (
    !object(reply) ||
    !object(reply.meta) ||
    !isUuid(reply.meta.requestId) ||
    response.headers.get("X-Request-ID") !== reply.meta.requestId ||
    (write?.verifyOperation && reply.meta.operationId !== write.key) ||
    !validate(reply.data)
  ) {
    throw new RewardError("暂时无法核对伙伴服务的回复。", 0);
  }
  const cursor = reply.meta.nextCursor ?? null;
  if ((cursor !== null && !isUuid(cursor)) || reply.meta.hasMore !== (cursor !== null)) {
    throw new RewardError("暂时无法核对账本的翻页位置。", 0);
  }
  return { data: reply.data, cursor };
}

export function rewardAsset(scope: RewardScope, assetId: string): string {
  return resource(scope) + `/rewards/assets/${encodeURIComponent(assetId)}`;
}

export async function snapshot(scope: RewardScope, cursor?: string, settle = false) {
  const path = cursor ? `/rewards?${new URLSearchParams({ cursor })}` : "/rewards";
  const read = await request(scope, path, 200, isRewardData);
  if (!sameId(read.data.childId, scope.childId)) throw new RewardError("儿童模式已切换。", 403);
  if (!settle || !read.data.settlementPending) return read;
  await boundChild(scope.signal, scope);
  const updated = await request(scope, "/rewards/sync", 200, isRewardData, { method: "POST" });
  if (!sameId(updated.data.childId, scope.childId)) throw new RewardError("儿童模式已切换。", 403);
  return updated;
}

export async function trainingReward(scope: RewardScope, eventId: string): Promise<TrainingReward> {
  if (!isUuid(eventId)) throw new RewardError("无法核对训练完成回执。", 0);
  const path = `/rewards/training/${eventId}`;
  async function read(): Promise<TrainingReward> {
    const { data } = await request(scope, path, 200, isTrainingReward);
    if (!sameId(data.completionEventId, eventId)) {
      throw new RewardError("奖励回执与本次训练不一致。", 0);
    }
    return data;
  }
  const original = await read();
  if (original.status !== "pending") return original;
  await boundChild(scope.signal, scope);
  await request(scope, "/rewards/sync", 200, isRewardData, { method: "POST" });
  return read();
}

export async function exchange(scope: RewardScope, body: ExchangeInput, key: string) {
  await boundChild(scope.signal, scope);
  const { data } = await request(scope, "/exchanges", 201, isExchangeReceipt, {
    method: "POST",
    body,
    key,
    verifyOperation: true,
  });
  if (data.ownedItemId !== body.itemId || data.priceVersion !== body.priceVersion) {
    throw new RewardError("暂时无法核对这笔兑换，请重新读取拥有清单。", 0);
  }
  await boundChild(scope.signal, scope);
  return data;
}

export async function saveOutfit(scope: RewardScope, body: OutfitInput, key: string) {
  await boundChild(scope.signal, scope);
  const { data } = await request(scope, "/outfit", 200, isOutfit, {
    method: "PUT",
    body,
    key: key.toLowerCase(),
    verifyOperation: true,
  });
  if (
    !sameSlots(data.slots, body.slots) ||
    (data.revision !== body.expectedRevision && data.revision !== body.expectedRevision + 1)
  ) {
    throw new RewardError("暂时无法核对这次保存，请重新读取已保存搭配。", 0);
  }
  await boundChild(scope.signal, scope);
  return data;
}

export async function claim(
  scope: RewardScope,
  identifier: string,
  key?: string,
): Promise<boolean> {
  const operation = key?.toLowerCase();
  if (operation !== undefined && !isUuid(operation)) {
    throw new RewardError("无法核对首次庆祝的操作编号。", 0);
  }
  const path = `/rewards/celebrations/${encodeURIComponent(identifier)}`;
  await boundChild(scope.signal, scope);
  const { data } = await request(scope, path, 200, isCelebration, {
    method: "POST",
    key: operation,
    verifyOperation: operation !== undefined,
  });
  await boundChild(scope.signal, scope);
  if (sameId(data.celebrationId, identifier)) return data.celebrate;
  if (operation) throw new RewardError("回执无法对应当前勋章庆祝。", 0);
  return false;
}

export function isForbidden(error: unknown): boolean {
  if (error instanceof WorkspaceError && error.status === 404) return true;
  return (
    (error instanceof RewardError ||
      error instanceof WorkspaceError ||
      error instanceof PracticeError) &&
    [401, 403, 410].includes(error.status)
  );
}

export function errorMessage(error: unknown): string {
  if (
    error instanceof RewardError ||
    error instanceof WorkspaceError ||
    error instanceof PracticeError
  ) {
    return error.message;
  }
  return navigator.onLine ? "暂时无法连接伙伴服务，请稍后重试。" : "当前网络离线，联网后可以重试。";
}
