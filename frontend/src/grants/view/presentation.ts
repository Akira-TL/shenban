import { editableDate, expiryFromDate, familyDate as calendarDate } from "../dates.ts";
import type { Consent, ConsentPurpose, GrantScope, GrantView } from "./contracts.ts";
import type { IconName } from "./dom.ts";

export const scopeLabels: Readonly<Record<GrantScope, string>> = {
  "report.read": "评估报告",
  "plan.read": "训练计划（只读）",
  "plan.write": "修改训练计划",
  "progress.read": "训练进度",
  "audio.read": "原始音频",
};

export const purposeLabels: Readonly<Record<ConsentPurpose, string>> = {
  service: "必要服务",
  recognition_adaptation: "识别适配",
  voice_synthesis: "个人声线",
  model_improvement: "模型改进",
};

export const scopeOrder: readonly GrantScope[] = [
  "report.read",
  "plan.read",
  "plan.write",
  "progress.read",
  "audio.read",
];

export const purposeOrder: readonly ConsentPurpose[] = [
  "service",
  "recognition_adaptation",
  "voice_synthesis",
  "model_improvement",
];

export function scopesText(scopes: readonly GrantScope[]): string {
  return scopes.map((scope) => scopeLabels[scope]).join("、") || "尚未选择范围";
}

export function purposesText(purposes: readonly ConsentPurpose[]): string {
  return purposes.map((purpose) => purposeLabels[purpose]).join("、") || "尚未选择用途";
}

export function grantAvailable(grant: GrantView): boolean {
  return (
    grant.status === "active" &&
    grant.authorization !== null &&
    grant.effectiveStatus === "active" &&
    grant.effectiveScopes.length > 0 &&
    grant.effectivePurposes.includes("service")
  );
}

export function grantStatus(grant: GrantView): { readonly text: string; readonly tone: string } {
  if (grant.effectiveStatus === "blocked") return { text: "当前不可访问", tone: "blocked" };
  if (grant.effectiveStatus === "expired" || grant.status === "expired")
    return { text: "已到期", tone: "muted" };
  if (grant.status === "revoked") return { text: "已撤回", tone: "muted" };
  if (grantAvailable(grant)) return { text: "已启用", tone: "active" };
  if (grant.status === "configured") return { text: "已配置 · 未启用", tone: "configured" };
  return { text: "当前不可访问", tone: "blocked" };
}

export function subjectLabel(grant: GrantView): string {
  if (grant.subjectType === "organization") return "机构";
  if (grant.subject.role === "therapist") return "康复师";
  if (grant.subject.role === "teacher") return "学校教师";
  return "协同人员";
}

export function subjectIcon(grant: GrantView): IconName {
  if (grant.subjectType === "organization") return "buildings";
  return grant.subject.role === "teacher" ? "graduation-cap" : "user-circle";
}

export function sensitiveState(
  grant: GrantView,
  feature: "audio.read" | "voice_synthesis" | "model_improvement",
): string {
  const audio = feature === "audio.read";
  const effective = audio
    ? grant.effectiveScopes.includes(feature)
    : grant.effectivePurposes.includes(feature);
  if (grantAvailable(grant) && effective) return "开启";
  const confirmed = audio
    ? grant.authorization?.scopes.includes(feature)
    : grant.authorization?.purposes.includes(feature);
  if (grant.status === "active" && confirmed) return "当前不可用";
  const configured = audio ? grant.scopes.includes(feature) : grant.purposes.includes(feature);
  return grant.needsConfirmation && configured ? "待确认" : "关闭";
}

function clockPart(
  parts: readonly Intl.DateTimeFormatPart[],
  type: "hour" | "minute" | "second",
): string {
  const value = parts.find((part) => part.type === type)?.value;
  if (!value) throw new Error("截止时刻无法核对");
  return value;
}

function localClock(instant: number, timezone: string, fraction: string): string {
  const parts = new Intl.DateTimeFormat("zh-CN", {
    timeZone: timezone,
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
    numberingSystem: "latn",
  }).formatToParts(instant);
  const second = clockPart(parts, "second");
  const time = `${clockPart(parts, "hour")}:${clockPart(parts, "minute")}`;
  if (second === "00" && !fraction) return time;
  return `${time}:${second}${fraction ? `.${fraction}` : ""}`;
}

function fullDayExpiry(
  value: string,
  instant: number,
  date: string,
  timezone: string,
): string | null {
  const day = editableDate(value, timezone);
  if (day === date) return null;
  try {
    return Date.parse(expiryFromDate(day, timezone)) === instant ? day : null;
  } catch {
    return null;
  }
}

export function familyDate(
  value: string | null,
  exclusive: boolean,
  timezone: string | null,
): string {
  if (!value) return "未设定期限";
  if (!timezone) return "家庭时区待核对";
  if (!/(?:Z|[+-]\d{2}:\d{2})$/iu.test(value)) return "期限待核对";
  const timestamp = Date.parse(value);
  if (!Number.isFinite(timestamp)) return "期限待核对";
  try {
    const date = calendarDate(timestamp, timezone);
    const fraction = value.match(/\.(\d+)(?:Z|[+-]\d{2}:\d{2})$/iu)?.[1]?.replace(/0+$/u, "") ?? "";
    const day = exclusive && !fraction ? fullDayExpiry(value, timestamp, date, timezone) : null;
    return day ?? `${date} ${localClock(timestamp, timezone, fraction)}`;
  } catch {
    return "期限待核对";
  }
}

export function consentStatus(consent: Consent, serverTime: string): string {
  if (consent.revokedAt !== null) return "已撤回";
  const now = Date.parse(serverTime);
  const expiry = consent.expiresAt === null ? null : Date.parse(consent.expiresAt);
  if (!Number.isFinite(now) || (expiry !== null && !Number.isFinite(expiry))) return "状态待核对";
  return expiry !== null && expiry <= now ? "已到期" : "已同意";
}
