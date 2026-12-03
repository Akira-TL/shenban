import { accessDenied, readProfile, responseStatus } from "../../collaboration/children/api.ts";
import { isUuid } from "../../grants/api/primitives.ts";

const displays = new WeakMap<HTMLElement, AbortController>();
const denied = "当前机构没有读取该儿童个人识别档案的有效授权。";
const unavailable = "个人识别档案暂时无法核对，请稍后重试。";

export async function showRecognitionProfile(
  container: HTMLElement,
  orgId: string,
  childId: string,
  signal: AbortSignal,
): Promise<void> {
  if (signal.aborted) return;
  displays.get(container)?.abort();
  const controller = new AbortController();
  displays.set(container, controller);
  const scope = AbortSignal.any([signal, controller.signal]);
  const panel = document.createElement("div");
  const status = document.createElement("p");
  status.className = "plan-notice";
  status.setAttribute("role", "status");
  status.textContent = "正在核对个人识别档案…";
  panel.append(status);
  container.append(panel);
  scope.addEventListener(
    "abort",
    () => {
      panel.remove();
      if (displays.get(container) === controller) displays.delete(container);
    },
    { once: true },
  );

  if (!isUuid(orgId) || !isUuid(childId)) {
    status.textContent = "无法核对当前机构和儿童。";
    return;
  }

  try {
    const profile = await readProfile({ orgId, childId }, scope);
    if (scope.aborted || panel.parentElement !== container) return;
    if (profile === null) {
      status.textContent = "尚未建立个人识别档案。";
    } else if (profile.status === "revoked") {
      status.textContent = denied;
    } else if (profile.status === "disabled") {
      status.textContent = "个人识别档案已停用。";
    } else if (!profile.active) {
      status.textContent = "个人识别档案已建立，当前未启用。";
    } else if (profile.modelVersionId !== null) {
      status.textContent = `当前启用个人识别档案第 ${profile.version} 版。`;
      const version = document.createElement("dl");
      const label = document.createElement("dt");
      const exact = document.createElement("dd");
      label.textContent = "启用的模型版本标识";
      exact.textContent = profile.modelVersionId;
      version.append(label, exact);
      panel.append(version);
    } else {
      status.textContent = unavailable;
    }
  } catch (error) {
    if (scope.aborted || panel.parentElement !== container) return;
    if (responseStatus(error) === 401) {
      status.textContent = "登录会话已失效，请重新登录。";
    } else {
      status.textContent = accessDenied(error) ? denied : unavailable;
    }
  }
}
