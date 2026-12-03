import { restoreSession } from "../account/api.ts";
import type { IdentityResponse, Membership } from "../account/contracts.ts";
import { activateChildMode, readChildMode, type ChildMode } from "../child-workspace/session.ts";
import { sameId } from "../grants/api/primitives.ts";
import type { Child } from "./contracts.ts";

export const adultPorts = {
  guardian: {
    title: "家长端",
    description: "管理孩子档案、训练和成长报告",
    icon: "users-three",
    path: "/parent",
  },
  therapist: {
    title: "康复师端",
    description: "查看授权档案、评估和康复计划",
    icon: "identification-card",
    path: "/therapist",
  },
  collaboration: {
    title: "协同管理端",
    description: "查看授权班组、训练进度和协同事项",
    icon: "chats",
    path: "/collaboration",
  },
  operations: {
    title: "成员与权限",
    description: "管理已获授权机构的成员权限",
    icon: "shield-check",
    path: "/team",
  },
} as const;

export const experiences = {
  expression: {
    title: "随时表达",
    description: "用文字或快捷短语说出想法，核对后可以播报。",
    icon: "music-note",
    path: "/",
  },
  training: {
    title: "趣味训练",
    description: "从已开放的课程和训练计划开始练习。",
    icon: "sparkle",
    path: "/training",
  },
  story: {
    title: "互动故事",
    description: "到绘本书架选择一本故事。",
    icon: "book-open-text",
    path: "/books",
  },
} as const;

export const microphonePurpose = [
  "只有你主动开始录音时，才会打开麦克风。",
  "录音用于你所选择的语音识别或跟读练习。录音权限由浏览器和系统管理。",
  "即使拒绝麦克风权限，也可以打字或使用快捷短语。",
] as const;

export type AdultPort = keyof typeof adultPorts;
export type Experience = keyof typeof experiences;

export function isAdultPort(value: string | undefined): value is AdultPort {
  return value !== undefined && Object.hasOwn(adultPorts, value);
}

export function isExperience(value: string | undefined): value is Experience {
  return value !== undefined && Object.hasOwn(experiences, value);
}

export function adultAccountPath(port: AdultPort): string {
  return `/account?${new URLSearchParams({ next: adultPorts[port].path })}`;
}

function activeAccount(session: IdentityResponse): boolean {
  return (
    session.data.status === "active" &&
    !session.data.roles.includes("child") &&
    Date.parse(session.meta.sessionExpiresAt) > Date.parse(session.meta.serverTime)
  );
}

export function canOpenAdultPort(port: AdultPort, session: IdentityResponse): boolean {
  if (!activeAccount(session)) return false;
  if (port === "guardian") return session.data.roles.includes("guardian");
  const now = Date.parse(session.meta.serverTime);
  const active = (membership: Membership) =>
    membership.status === "active" &&
    sameId(membership.userId, session.data.userId) &&
    Date.parse(membership.expiresAt) > now;
  return session.data.memberships.some((member) => {
    if (!active(member)) return false;
    if (port === "therapist") return member.role === "therapist";
    if (port === "collaboration")
      return member.role === "teacher" || member.role === "collaborator";
    return (
      member.role === "admin" &&
      member.actions.includes("members.read") &&
      member.resources.some((id) => sameId(id, member.orgId))
    );
  });
}

function checkChild(mode: ChildMode, child: Child): ChildMode {
  if (!sameId(mode.childId, child.childId) || mode.dataOrigin !== child.dataOrigin) {
    throw new Error("当前设备的儿童模式与本次建档儿童不一致，请通过账号核对。");
  }
  return mode;
}

export async function openChildWorkspace(
  child: Child,
  original: IdentityResponse,
  signal: AbortSignal,
): Promise<ChildMode> {
  const requestSignal = () => AbortSignal.any([signal, AbortSignal.timeout(15000)]);
  const current = await readChildMode(requestSignal());
  signal.throwIfAborted();
  if (current.data) return checkChild(current.data, child);
  const guardian = await restoreSession(requestSignal());
  signal.throwIfAborted();
  if (
    !activeAccount(guardian) ||
    !guardian.data.roles.includes("guardian") ||
    guardian.meta.sessionId !== original.meta.sessionId ||
    guardian.meta.sessionId !== current.meta.sessionId ||
    guardian.data.userId !== original.data.userId ||
    guardian.data.identityProvider !== original.data.identityProvider ||
    guardian.data.identitySubject !== original.data.identitySubject
  ) {
    throw new Error("监护账号或会话已变化，请重新登录后核对孩子。");
  }
  try {
    const result = await activateChildMode(child.childId, guardian.meta.csrfToken, requestSignal());
    signal.throwIfAborted();
    if (result.data && result.meta.sessionId !== guardian.meta.sessionId)
      return checkChild(result.data, child);
  } catch (error) {
    signal.throwIfAborted();
    const recovered = await readChildMode(requestSignal()).catch(() => null);
    signal.throwIfAborted();
    if (recovered?.data) return checkChild(recovered.data, child);
    throw error;
  }
  throw new Error("暂时无法确认儿童工作区，请重新核对。");
}

export function childExperiencePath(childId: string, entry: Experience, recording = false): string {
  const query = new URLSearchParams({ childId });
  const focus = recording && entry === "expression" ? "#record-button" : "";
  return `${experiences[entry].path}?${query}${focus}`;
}
