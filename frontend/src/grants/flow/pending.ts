import { isUuid } from "../../children/contracts.ts";
import type { SubjectType } from "../api/index.ts";

export interface PendingGrant {
  readonly userId: string;
  readonly childId: string;
  readonly subjectType: SubjectType;
  readonly subjectId: string;
  readonly orgId: string;
  readonly operationId: string;
  readonly expectedRevision: number;
  readonly action: "configured" | "active" | "revoked";
}

interface StoragePort {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
}

const key = "shenban.grant-operations.v1";

function valid(value: unknown): value is PendingGrant {
  return (
    typeof value === "object" &&
    value !== null &&
    !Array.isArray(value) &&
    Object.keys(value).length === 8 &&
    "userId" in value &&
    isUuid(value.userId) &&
    "childId" in value &&
    isUuid(value.childId) &&
    "subjectType" in value &&
    (value.subjectType === "person" || value.subjectType === "organization") &&
    "subjectId" in value &&
    isUuid(value.subjectId) &&
    "orgId" in value &&
    isUuid(value.orgId) &&
    "operationId" in value &&
    isUuid(value.operationId) &&
    "expectedRevision" in value &&
    typeof value.expectedRevision === "number" &&
    Number.isSafeInteger(value.expectedRevision) &&
    value.expectedRevision >= 0 &&
    "action" in value &&
    (value.action === "configured" || value.action === "active" || value.action === "revoked")
  );
}

export class GrantLedger {
  private readonly storage: StoragePort;

  constructor(storage?: StoragePort) {
    this.storage = storage ?? {
      getItem: (name) => localStorage.getItem(name),
      setItem: (name, value) => localStorage.setItem(name, value),
    };
  }

  private all(): PendingGrant[] {
    const stored = this.storage.getItem(key);
    if (stored === null) return [];
    if (stored.length > 32768) throw new Error("恢复标识无法安全读取，新的提交已暂停。");
    let values: unknown;
    try {
      values = JSON.parse(stored);
    } catch {
      throw new Error("恢复标识无法解析，请先核对原操作，新的提交已暂停。");
    }
    if (!Array.isArray(values) || values.length > 20 || !values.every(valid))
      throw new Error("恢复标识不完整，请先核对原操作，新的提交已暂停。");
    const identities = values.map((item) => `${item.userId}:${item.childId}`);
    if (new Set(identities).size !== identities.length)
      throw new Error("同一孩子存在重复恢复标识，请先核对原操作。");
    return values;
  }

  read(userId: string): readonly PendingGrant[] {
    if (!isUuid(userId)) throw new Error("请重新读取账号后核对原操作。");
    return this.all().filter((item) => item.userId === userId);
  }

  remember(item: PendingGrant): void {
    if (!valid(item)) throw new Error("本次操作标识不完整，尚未发送。");
    const current = this.all();
    const existing = current.find(
      (row) => row.userId === item.userId && row.childId === item.childId,
    );
    if (existing && existing.operationId !== item.operationId)
      throw new Error("这个孩子还有一项请求待核对，请先查询原操作。");
    if (existing) {
      if (
        existing.subjectType !== item.subjectType ||
        existing.subjectId !== item.subjectId ||
        existing.orgId !== item.orgId ||
        existing.expectedRevision !== item.expectedRevision ||
        existing.action !== item.action
      )
        throw new Error("原标识已用于不同内容，本次尚未发送。");
      return;
    }
    if (current.length >= 20) throw new Error("待核对请求较多，请先核对原操作后再提交。");
    this.storage.setItem(key, JSON.stringify([...current, item]));
  }

  finish(item: PendingGrant): void {
    const current = this.all();
    const remaining = current.filter(
      (row) =>
        !(
          row.userId === item.userId &&
          row.childId === item.childId &&
          row.subjectType === item.subjectType &&
          row.subjectId === item.subjectId &&
          row.orgId === item.orgId &&
          row.expectedRevision === item.expectedRevision &&
          row.action === item.action &&
          row.operationId === item.operationId
        ),
    );
    if (remaining.length !== current.length) this.storage.setItem(key, JSON.stringify(remaining));
  }
}
