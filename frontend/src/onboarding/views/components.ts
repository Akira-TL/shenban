import type { OnboardingState } from "../state.ts";
import { networkReady } from "../state.ts";

export function escape(value: string): string {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

export function icon(name: string, extra = ""): string {
  return `<i class="ph-duotone ph-${name} ${extra}" aria-hidden="true"></i>`;
}

export function button(action: string, label: string, disabled = false, secondary = false): string {
  return `<button type="button" data-action="${action}"
    class="${secondary ? "secondary-button" : "primary-button"}"
    ${disabled ? "disabled" : ""}>${label}</button>`;
}

export function fieldError(state: OnboardingState, field: string): string {
  const errors = state.errors.filter((error) => error.field.replace(/^profile\./, "") === field);
  return `<span id="${field}-error" class="field-error" ${errors.length ? "" : "hidden"}>
    ${escape(errors.map((error) => error.message).join("；"))}</span>`;
}

export function invalid(state: OnboardingState, field: string): string {
  return String(state.errors.some((error) => error.field.replace(/^profile\./, "") === field));
}

export function accountLink(role = "guardian"): string {
  const returnTo = returningToChildren() ? "&returnTo=children" : "";
  return `/account?next=/onboarding&role=${encodeURIComponent(role)}${returnTo}`;
}

export function returningToChildren(search = location.search): boolean {
  const values = new URLSearchParams(search).getAll("returnTo");
  return values.length === 1 && values[0] === "children";
}

export function loadingOrUnavailable(state: OnboardingState): string {
  if (state.access === "loading") {
    return `<section class="status-card" role="status">${icon("circle-notch", "spinner")}
      <h2>正在读取建档条件</h2><p>正在核对账号、适用规则与文档，请稍候。</p></section>`;
  }
  const signedOut = state.access === "signedOut";
  const reason = state.context?.reason;
  return `<section class="status-card">${icon(signedOut ? "user-circle" : "shield-warning")}
    <h2>${signedOut ? "请监护人先登录" : "当前尚不能建档"}</h2>
    <p>${escape(
      reason ||
        (signedOut
          ? "创建儿童档案需要监护人的真实账号及验证引用。"
          : "建档规则或完整文档尚未就绪，请重新读取服务状态。"),
    )}</p>
    <a class="primary-button" href="${accountLink(state.role ?? "child")}">${signedOut ? "前往账号服务" : "查看账号"}
      ${icon("arrow-right")}</a>
    ${button("reload", "重新读取建档条件", state.busy !== null || !networkReady(state), true)}</section>`;
}

export function syntheticExplanation(state: OnboardingState): string {
  const context = state.context;
  if (context?.dataOrigin !== "synthetic") return "";
  const text =
    context.reason ||
    context.documents.map((document) => `${document.title}\n${document.text}`).join("\n\n");
  return text
    ? `<details class="test-explanation"><summary>查看服务提供的测试说明</summary>
    <div class="document-text">${escape(text)}</div></details>`
    : "";
}
