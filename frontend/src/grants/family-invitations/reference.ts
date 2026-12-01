import { isUuid } from "../api/primitives.ts";
import type { FamilyInvitationBinding } from "./contracts.ts";

function key(binding: FamilyInvitationBinding): string {
  return [
    "shenban.family-invitation.v1",
    binding.guardianId,
    binding.familyId,
    binding.childId,
  ].join(".");
}

export function pendingId(binding: FamilyInvitationBinding): string | null {
  const id = sessionStorage.getItem(key(binding));
  if (id !== null && !isUuid(id)) throw new Error("上一次家庭邀请的操作标识无法读取。");
  return id;
}

export function rememberId(binding: FamilyInvitationBinding, operation: string): void {
  if (!isUuid(operation) || (pendingId(binding) !== null && pendingId(binding) !== operation))
    throw new Error("这位孩子有一项家庭邀请待核对，请先查询。");
  sessionStorage.setItem(key(binding), operation);
  if (pendingId(binding) !== operation) throw new Error("浏览器未能保留本次提交标识。");
}

export function forgetId(binding: FamilyInvitationBinding, operation: string): void {
  if (pendingId(binding) === operation) sessionStorage.removeItem(key(binding));
}
