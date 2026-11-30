import { familyToday, validateProfile } from "../../onboarding/profile.ts";
import type { ProfileDraft } from "../../onboarding/profile.ts";
import type { ProfileRules } from "../../onboarding/contracts.ts";
import type { Child, FieldError, UpdateBody } from "../contracts.ts";
import type { Editor } from "../state.ts";

export function childDraft(child: Child): ProfileDraft {
  return {
    nickname: child.nickname,
    ageMode: child.birthDate ? "birthDate" : "ageYears",
    birthDate: child.birthDate ?? "",
    ageYears: child.ageYears?.toString() ?? "",
    gender: child.gender,
  };
}

export function draftChanged(editor: Editor): boolean {
  const previous = childDraft(editor.original);
  const draft = editor.draft;
  return (
    editor.avatarMode !== "original" ||
    previous.nickname !== draft.nickname ||
    previous.ageMode !== draft.ageMode ||
    previous.birthDate !== draft.birthDate ||
    previous.ageYears !== draft.ageYears ||
    previous.gender !== draft.gender
  );
}

export function updateBody(
  editor: Editor,
  rules: ProfileRules,
  serverTime: string,
): { readonly body: UpdateBody | null; readonly errors: readonly FieldError[] } {
  const result = validateProfile(editor.draft, rules, serverTime);
  if (!result.profile) return { body: null, errors: result.errors };
  const profile = result.profile;
  const avatar =
    editor.avatarMode === "default"
      ? { avatarAssetId: null }
      : editor.avatarMode === "selected" && editor.avatar?.kind === "builtin"
        ? { avatarAssetId: editor.avatar.assetId }
        : {};
  return {
    errors: [],
    body: {
      ...(profile.nickname !== editor.original.nickname ? { nickname: profile.nickname } : {}),
      ...(profile.gender !== editor.original.gender ? { gender: profile.gender } : {}),
      ...(editor.draft.ageMode === "ageYears"
        ? {
            ...(editor.original.birthDate !== null ? { birthDate: null } : {}),
            ...(editor.original.birthDate !== null || editor.original.ageYears !== profile.ageYears
              ? { ageYears: profile.ageYears }
              : {}),
          }
        : profile.birthDate !== editor.original.birthDate
          ? { birthDate: profile.birthDate }
          : {}),
      ...avatar,
      expectedRevision: editor.original.revision,
    },
  };
}

export function displayAge(child: Child, serverTime: string, timezone: string): string {
  if (!child.birthDate) return child.ageYears === null ? "年龄未填写" : `${child.ageYears}岁`;
  try {
    const today = familyToday(serverTime, timezone);
    let age = Number(today.slice(0, 4)) - Number(child.birthDate.slice(0, 4));
    if (today.slice(5) < child.birthDate.slice(5)) age -= 1;
    return Number.isSafeInteger(age) && age >= 0 ? `${age}岁` : "年龄待核对";
  } catch {
    return "年龄待核对";
  }
}
