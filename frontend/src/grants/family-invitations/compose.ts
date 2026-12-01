import type { FamilyInvitationContextReply, CreateFamilyInvitationBody } from "./contracts.ts";
import { isUuid } from "../api/primitives.ts";
import { expiryFromDate } from "../dates.ts";

export interface InvitationDraft {
  name: string;
  contact: string;
  duration: string;
  date: string;
  minutes: string;
  confirmed: boolean;
}

export function emptyDraft(): InvitationDraft {
  return { name: "", contact: "", duration: "", date: "", minutes: "", confirmed: false };
}

export function latestExpiry(context: FamilyInvitationContextReply): number {
  const rule = context.data.rules.find((item) => item.role === "co_guardian");
  if (!context.data.available || !context.data.validUntil || !rule?.actions.includes("child.read"))
    throw new Error(context.data.reason ?? "当前家庭尚无可用的共同监护邀请政策。");
  return Math.min(
    Date.parse(context.data.validUntil),
    Date.parse(context.meta.serverTime) + rule.maximumDurationSeconds * 1000,
  );
}

export function invitationExpiry(
  draft: InvitationDraft,
  context: FamilyInvitationContextReply,
): string {
  const start = Date.parse(context.meta.serverTime);
  const maximum = latestExpiry(context);
  let end: number;
  if (draft.duration === "maximum") end = maximum;
  else if (draft.duration === "date" && context.data.timezone)
    end = Date.parse(expiryFromDate(draft.date, context.data.timezone));
  else {
    const minutes = draft.duration === "custom" ? draft.minutes : draft.duration;
    if (!/^\d+$/.test(minutes) || !Number.isSafeInteger(Number(minutes)) || Number(minutes) < 1)
      throw new Error("请选择有效期或填写分钟数。");
    end = start + Number(minutes) * 60000;
  }
  if (!Number.isFinite(end) || end <= start || end > maximum)
    throw new Error("邀请的截止时间超出当前允许的有效期，请重新选择。");
  return new Date(Math.floor(end / 1000) * 1000).toISOString();
}

export function invitationBody(
  draft: InvitationDraft,
  context: FamilyInvitationContextReply,
  now: number,
): CreateFamilyInvitationBody {
  const { data } = context;
  if (
    !data.policyVersion ||
    !data.policyDigest ||
    !data.available ||
    !data.validUntil ||
    Date.parse(data.validUntil) <= now
  )
    throw new Error("邀请政策已到期，请重新读取。");
  const name = draft.name.trim().normalize("NFC");
  let contact = draft.contact.trim().normalize("NFC");
  if (!name || [...name].length > 30 || /\p{C}/u.test(name))
    throw new Error("请填写1至30字的家人称呼。");
  if (data.dataOrigin === "synthetic") {
    const id = contact.replace(/^local_research:/, "");
    if (!isUuid(id)) throw new Error("请填写受邀人的本机测试账号标识。");
    contact = "local_research:" + id.toLowerCase();
  }
  if (!contact || [...contact].length > 256 || /\p{C}/u.test(contact))
    throw new Error("请填写受邀人用于身份核验的联系方式。");
  const expiresAt = invitationExpiry(draft, context);
  if (Date.parse(expiresAt) <= now) throw new Error("邀请有效期已过，请重新选择。");
  if (!draft.confirmed) throw new Error("请核对孩子、家人、权限和截止时间后再确认。");
  return {
    childId: data.childId,
    inviteeContact: contact,
    name,
    role: "co_guardian",
    expiresAt,
    policyVersion: data.policyVersion,
    policyDigest: data.policyDigest,
  };
}
