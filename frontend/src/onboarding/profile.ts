import type { ChildProfile, FieldError, Gender, ProfileRules } from "./contracts.ts";

export interface ProfileDraft {
  nickname: string;
  ageMode: "birthDate" | "ageYears";
  birthDate: string;
  ageYears: string;
  gender: Gender;
}

export function emptyDraft(): ProfileDraft {
  return { nickname: "", ageMode: "ageYears", birthDate: "", ageYears: "", gender: "undisclosed" };
}

function calendarDate(value: string): Date | null {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return null;
  const date = new Date(`${value}T00:00:00.000Z`);
  return Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === value ? date : null;
}

export function familyToday(serverTime: string, timezone: string): string {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: timezone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(new Date(serverTime));
  const part = (type: Intl.DateTimeFormatPartTypes): string =>
    parts.find((item) => item.type === type)?.value ?? "";
  return `${part("year")}-${part("month")}-${part("day")}`;
}

export function validateProfile(
  draft: ProfileDraft,
  rules: ProfileRules,
  serverTime: string,
): { readonly profile: ChildProfile | null; readonly errors: readonly FieldError[] } {
  const errors: FieldError[] = [];
  const nickname = draft.nickname.normalize("NFC").trim();
  if (!nickname || Array.from(nickname).length > rules.nicknameLimit) {
    errors.push({
      field: "nickname",
      code: "INVALID",
      message: `昵称须为1—${rules.nicknameLimit}个字符。`,
    });
  }
  let ageYears: number | undefined;
  let birthDate: string | undefined;
  const message = `请填写${rules.minAge}—${rules.maxAge}周岁范围内的整数年龄。`;
  if (draft.ageMode === "ageYears") {
    const value = draft.ageYears.trim();
    ageYears = /^\d+$/.test(value) ? Number(value) : NaN;
    if (!Number.isSafeInteger(ageYears) || ageYears < rules.minAge || ageYears > rules.maxAge) {
      errors.push({ field: "ageYears", code: "INVALID", message });
    }
  } else {
    const birth = calendarDate(draft.birthDate);
    const todayText = familyToday(serverTime, rules.timezone);
    const today = calendarDate(todayText);
    if (!birth || !today || draft.birthDate > todayText) {
      errors.push({
        field: "birthDate",
        code: "INVALID",
        message: "请选择有效且不晚于今天的出生日期。",
      });
    } else {
      let age = today.getUTCFullYear() - birth.getUTCFullYear();
      if (todayText.slice(5) < draft.birthDate.slice(5)) age -= 1;
      if (age < rules.minAge || age > rules.maxAge) {
        errors.push({
          field: "birthDate",
          code: "INVALID",
          message: `按家庭时区计算，年龄须为${rules.minAge}—${rules.maxAge}周岁。`,
        });
      }
      birthDate = draft.birthDate;
    }
  }
  return {
    errors,
    profile:
      errors.length > 0
        ? null
        : {
            nickname,
            gender: draft.gender,
            ...(birthDate === undefined ? {} : { birthDate }),
            ...(ageYears === undefined ? {} : { ageYears }),
          },
  };
}
