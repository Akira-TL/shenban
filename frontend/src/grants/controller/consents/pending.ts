import { isConsentPurpose } from "../../../consents/guards.ts";
import {
  isList,
  isObject,
  isUuid,
  onlyKeys,
  unique,
} from "../../../member-invitations/primitives.ts";
import type { FamilyScope } from "../../flow/state.ts";
import type { ConsentPending } from "./contracts.ts";

const key = "shenban.family-consent.pending.v1";

type PendingServiceWithdrawal = ConsentPending & {
  readonly action: "revoke";
  readonly purpose: "service";
  readonly consentId: string;
};

export function isPendingServiceWithdrawal(item: ConsentPending): item is PendingServiceWithdrawal {
  return item.action === "revoke" && item.purpose === "service" && item.consentId !== null;
}

function isPending(value: unknown): value is ConsentPending {
  return (
    isObject(value) &&
    onlyKeys(value, [
      "actorId",
      "childId",
      "purpose",
      "operationId",
      "consentId",
      "expectedRevision",
      "action",
    ]) &&
    "actorId" in value &&
    isUuid(value.actorId) &&
    "childId" in value &&
    isUuid(value.childId) &&
    "purpose" in value &&
    isConsentPurpose(value.purpose) &&
    "operationId" in value &&
    isUuid(value.operationId) &&
    "expectedRevision" in value &&
    typeof value.expectedRevision === "number" &&
    Number.isSafeInteger(value.expectedRevision) &&
    value.expectedRevision >= 0 &&
    "consentId" in value &&
    "action" in value &&
    ((value.action === "create" && value.consentId === null) ||
      (value.action === "revoke" && isUuid(value.consentId) && value.expectedRevision > 0))
  );
}

export class ConsentPendingStore {
  private readonly storage: () => Storage;

  constructor(storage: () => Storage = () => sessionStorage) {
    this.storage = storage;
  }

  private all(): readonly ConsentPending[] {
    const text = this.storage().getItem(key);
    if (text === null) return [];
    const value: unknown = JSON.parse(text);
    if (
      !isObject(value) ||
      !onlyKeys(value, ["version", "items"]) ||
      !("version" in value) ||
      value.version !== 1 ||
      !("items" in value) ||
      !isList(value.items, isPending) ||
      !unique(value.items.map((item) => `${item.actorId}:${item.childId}:${item.purpose}`))
    )
      throw new Error("待核对标识无法读取；请保留当前页面并联系维护人员。");
    return value.items;
  }

  list(scope: Pick<FamilyScope, "userId" | "childId">): readonly ConsentPending[] {
    return this.all().filter(
      (item) => item.actorId === scope.userId && item.childId === scope.childId,
    );
  }

  save(pending: ConsentPending): void {
    if (!isPending(pending)) throw new Error("本次核对标识无效，尚未发送修改。");
    const items = this.all();
    if (
      items.some(
        (item) =>
          item.actorId === pending.actorId &&
          item.childId === pending.childId &&
          item.purpose === pending.purpose,
      )
    )
      throw new Error("这个用途仍有原提交待核对，请先查询原结果。");
    this.storage().setItem(key, JSON.stringify({ version: 1, items: [...items, pending] }));
  }

  remove(pending: ConsentPending): void {
    const items = this.all().filter(
      (item) =>
        !(
          item.actorId === pending.actorId &&
          item.childId === pending.childId &&
          item.operationId === pending.operationId &&
          item.purpose === pending.purpose
        ),
    );
    if (items.length) this.storage().setItem(key, JSON.stringify({ version: 1, items }));
    else this.storage().removeItem(key);
  }
}
