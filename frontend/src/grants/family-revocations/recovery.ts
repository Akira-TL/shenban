import { MemberInvitationError } from "../../member-invitations/http.ts";
import { GrantError } from "../api/errors.ts";
import { noLaterThan, sameInstant } from "../api/primitives.ts";
import type { FamilyInvitationBinding } from "../family-invitations/contracts.ts";
import { invalidReceipt, readRevocationOperation } from "./client.ts";
import { readCurrent } from "./current.ts";
import { currentDescription, revoked, sameSubject } from "./model.ts";
import type { FamilyResource, PendingRevocation } from "./model.ts";

export function statusOf(error: unknown): number {
  return error instanceof MemberInvitationError || error instanceof GrantError ? error.status : 0;
}

export interface RevocationCheck {
  readonly complete: boolean;
  readonly message: string;
  readonly retryTarget?: FamilyResource;
}

export async function checkRevocation(
  binding: FamilyInvitationBinding,
  pending: PendingRevocation,
  observe: (serverTime: string) => void,
  receipt?: FamilyResource,
  before?: FamilyResource,
): Promise<RevocationCheck> {
  let missing = false;
  if (!receipt) {
    try {
      const original = await readRevocationOperation(binding, pending);
      if (before && !sameSubject(before, original.data))
        throw invalidReceipt(original.meta.requestId);
      receipt = original.data;
      observe(original.meta.serverTime);
    } catch (error: unknown) {
      if ([401, 403].includes(statusOf(error)) || binding.signal?.aborted) throw error;
      missing =
        error instanceof MemberInvitationError &&
        error.status === 404 &&
        error.details?.code === "RESOURCE_NOT_FOUND";
    }
  }
  const operation = pending.kind === "invitation" ? "邀请撤回" : "关系撤销";
  const history = receipt
    ? `已核对原${operation}回执（版本 ${receipt.revision}）。`
    : missing
      ? `尚未查到本人的原${operation}回执。`
      : `暂时无法核对原${operation}结果。`;
  let target: FamilyResource;
  let serverTime: string;
  try {
    const latest = await readCurrent(
      binding,
      pending,
      receipt?.revision ?? pending.expectedRevision,
    );
    target = latest.target;
    serverTime = latest.serverTime;
    const known = receipt ?? before;
    if (
      (known && (!sameSubject(known, target) || !noLaterThan(known.updatedAt, target.updatedAt))) ||
      (receipt &&
        receipt.revision === target.revision &&
        (!revoked(target) || !sameInstant(receipt.updatedAt, target.updatedAt)))
    )
      throw invalidReceipt(null);
    observe(latest.serverTime);
  } catch (error: unknown) {
    if ([401, 403].includes(statusOf(error)) || binding.signal?.aborted) throw error;
    return { complete: false, message: history + "当前状态尚未核实，请稍后查询原操作。" };
  }
  return {
    complete: receipt !== undefined,
    message:
      history + currentDescription(target, serverTime) + (receipt ? "" : "原操作标识已保留。"),
    retryTarget: missing && target.revision === pending.expectedRevision ? target : undefined,
  };
}
