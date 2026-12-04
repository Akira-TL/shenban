import { contextReady, networkReady, operationLocked } from "./state.ts";
import type { OnboardingState } from "./state.ts";
import { escape, icon } from "./views/components.ts";
import { footer, screenContent } from "./views/content.ts";
import { dialogContent } from "./views/dialog.ts";

const titles = ["欢迎来到声伴", "选择角色", "创建儿童档案", "监护人授权", "初始化完成"] as const;

export function render(state: OnboardingState, celebrate = false): void {
  const root = document.querySelector<HTMLElement>("#onboarding-app");
  if (!root) throw new Error("引导入口缺失");
  const title =
    state.step === 2 && state.adultPort ? "选择使用端" : (titles[state.step - 1] ?? "声伴");
  const headerTitle =
    state.step === 3 || state.step === 4
      ? `<h1 id="step-title" class="page-title" tabindex="-1">${escape(title)}</h1>`
      : state.step === 1
        ? ""
        : `<p class="page-title">${escape(title)}</p>`;
  document.title = `${title} · 声伴`;
  const origin = state.child?.dataOrigin ?? state.context?.dataOrigin;
  const locked = state.busy !== null || operationLocked(state);
  const retryTime = state.notice?.retryAt;
  root.innerHTML = `<div class="onboarding-layout">
    <aside class="desktop-intro" aria-label="声伴"><img class="desktop-logo" src="/assets/brand/logo.png" alt="声伴" />
      <p class="desktop-eyebrow">每一次表达，都值得被听见</p><h2>慢慢说，<br />我们一直在。</h2>
      <img class="desktop-companion" src="/assets/brand/companion.png" alt="" />
      <p class="quiet">让表达更轻松，让陪伴更温暖。</p></aside>
    <main class="onboarding-shell" data-step="${state.step}" aria-busy="${state.busy !== null}">
      <header class="page-header">${
        state.step === 1
          ? `<a class="icon-button" href="/" aria-label="返回首页">
              <i class="ph-duotone ph-caret-left" aria-hidden="true"></i></a>`
          : state.step === 5
            ? '<span class="header-spacer"></span>'
            : `<button type="button" class="icon-button" data-action="back"
                aria-label="${state.step === 2 && state.adultPort ? "返回身份选择" : "返回上一步"}"
                ${locked ? "disabled" : ""}>${icon("caret-left")}</button>`
      }
        ${headerTitle}<span class="header-spacer"></span></header>
      ${
        state.step > 1 && state.step < 5
          ? `<ol class="step-indicator" aria-label="建档步骤">${titles
              .map(
                (label, index) =>
                  `<li class="${index < state.step ? "reached" : ""}"
                    ${index + 1 === state.step ? 'aria-current="step"' : ""}>
          <span class="sr-only">${index + 1}，${label}</span></li>`,
              )
              .join("")}</ol>`
          : ""
      }
      ${origin === "synthetic" ? '<p class="data-watermark" role="note">合成资料测试 · 仅限虚构资料</p>' : ""}
      <div id="connection-notice" class="offline-notice" role="status" ${state.online ? "hidden" : ""}>
        网络已断开，草稿仍保留在本页。恢复网络后请查询原操作状态。</div>
      <div id="onboarding-notice" class="notice" role="alert" tabindex="-1" ${state.notice ? "" : "hidden"}>
        <p>${escape(state.notice?.message ?? "")}</p>
        ${state.notice?.requestId ? `<p class="request-id">请求标识：${escape(state.notice.requestId)}</p>` : ""}
        ${retryTime ? `<p>请在${escape(new Date(retryTime).toLocaleTimeString("zh-CN"))}后重试。</p>` : ""}
      </div>
      <div class="page-content">${screenContent(state, celebrate)}</div>
      <footer class="page-footer">${footer(state)}</footer>
    </main></div>
    <dialog id="onboarding-dialog" aria-labelledby="dialog-title">${dialogContent(state)}</dialog>`;
  if (state.modal) {
    document.querySelector<HTMLDialogElement>("#onboarding-dialog")?.showModal();
  }
}

export function updateConsentButton(state: OnboardingState): void {
  const submit = document.querySelector<HTMLButtonElement>('[data-action="submit"]');
  if (!submit) return;
  submit.disabled =
    !contextReady(state) ||
    !state.service ||
    !state.verificationRef.trim() ||
    !networkReady(state) ||
    state.busy !== null ||
    operationLocked(state);
}

export function focusTarget(selector = "#step-title"): void {
  document.querySelector<HTMLElement>(selector)?.focus({ preventScroll: true });
}

export function renderFieldErrors(state: OnboardingState): void {
  for (const field of [
    "nickname",
    "birthDate",
    "ageYears",
    "gender",
    "service",
    "modelImprovement",
    "verificationRef",
  ]) {
    const errors = state.errors.filter((error) => error.field.replace(/^profile\./, "") === field);
    const input = document.getElementById(field);
    input?.setAttribute("aria-invalid", String(errors.length > 0));
    const message = document.getElementById(`${field}-error`);
    if (message) {
      message.textContent = errors.map((error) => error.message).join("；");
      message.hidden = errors.length === 0;
    }
  }
}
