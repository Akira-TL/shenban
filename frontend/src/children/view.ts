import type { ChildrenState } from "./state.ts";
import { busy } from "./state.ts";
import { button, escape, icon, notice } from "./views/components.ts";
import { childDetail, pendingPanel } from "./views/detail.ts";
import { dialogContent } from "./views/dialogs.ts";
import { listPanel } from "./views/list.ts";

function accessContent(state: ChildrenState): string {
  const loading = state.access === "loading";
  const signedOut = state.access === "signedOut";
  const forbidden = state.access === "forbidden";
  const stale = state.access === "stale";
  const title = loading
    ? "正在核对账号与监护权限"
    : signedOut
      ? "请使用监护人账号登录"
      : forbidden
        ? "当前账号不能管理儿童档案"
        : stale
          ? "页面已暂停，资料需要重新核对"
          : "暂时无法读取账号";
  return `<section class="ch-access-card" aria-busy="${loading}">${icon(loading ? "circle-notch" : "shield-check")}
    <h2 tabindex="-1" id="ch-access-title">${title}</h2>
    <p>${
      loading
        ? "档案只会在身份及权限核对完成后显示。"
        : forbidden
          ? "家长管理需要有效监护身份及逐儿童关联，选择角色不会赋予权限。"
          : signedOut
            ? "登录后返回孩子管理，再读取有权访问的儿童。"
            : "确认网络和会话状态后，重新读取服务器资料。"
    }</p>
    ${notice(state.notice)}${
      !loading
        ? `<div class="ch-access-actions">
      <a class="ch-primary" href="/account?next=/children">${icon("user-circle")}前往账号服务</a>
      ${button("reload", "重新核对", !state.online, "ch-secondary")}</div>`
        : ""
    }</section>`;
}

function readyContent(state: ChildrenState): string {
  const policyReason =
    state.contextError ??
    (!state.context?.available ? (state.context?.reason ?? "儿童档案规则暂未读到。") : null);
  const synthetic =
    state.context?.dataOrigin === "synthetic" ||
    state.children.some((child) => child.dataOrigin === "synthetic");
  return `${synthetic ? `<div class="ch-test-notice">${icon("flask")}当前包含虚构测试资料，请勿填写真实儿童信息。</div>` : ""}
    ${notice(state.notice, "ch-page-notice")}
    ${
      policyReason
        ? `<div class="ch-policy-notice" role="status"><p>${escape(policyReason)}</p>
      <p>现有可见档案仍按实际权限读取，编辑和归档需等待规则可用。</p>
      ${button("reload-context", "重新读取档案规则", !state.online || busy(state), "ch-quiet")}</div>`
        : ""
    }
    ${pendingPanel(state)}
    <div class="ch-workspace">${listPanel(state)}<section class="ch-detail-panel" aria-label="当前儿童详情"
      aria-busy="${state.detailPhase === "loading"}">${childDetail(state)}</section></div>`;
}

function familyNavigation(state: ChildrenState): string {
  const selected = state.detailPhase === "ready" ? state.child?.childId : null;
  const search = selected ? `?childId=${encodeURIComponent(selected)}` : "";
  const tabs = [
    ["/parent", "house", "首页"],
    ["/parent/training", "clipboard-text", "训练"],
    ["/parent/reports", "chart-bar", "报告"],
    ["/parent/messages", "chat-circle-dots", "消息"],
    ["/parent/me", "user", "我的"],
  ] as const;
  return `<nav class="ch-mobile-nav" aria-label="家长导航">${tabs
    .map(([path, name, label]) => {
      const active = label === "我的" ? 'aria-current="page"' : "";
      return `<a href="${path}${search}" data-leave ${active}>${icon(name)}${label}</a>`;
    })
    .join("")}</nav>`;
}

interface FocusSnapshot {
  readonly id: string;
  readonly start: number | null;
  readonly end: number | null;
}

function snapshot(): FocusSnapshot | null {
  const active = document.activeElement;
  if (!(active instanceof HTMLElement) || !active.id) return null;
  return {
    id: active.id,
    start:
      active instanceof HTMLInputElement || active instanceof HTMLTextAreaElement
        ? active.selectionStart
        : null,
    end:
      active instanceof HTMLInputElement || active instanceof HTMLTextAreaElement
        ? active.selectionEnd
        : null,
  };
}

export function render(state: ChildrenState, focus?: string): void {
  const previous = snapshot();
  const root = document.querySelector<HTMLElement>("#children-app");
  if (!root) throw new Error("孩子管理入口缺失");
  root.innerHTML = `<div class="ch-shell"><header class="ch-header">
    <a href="/account?next=/children" data-leave class="ch-brand"
    aria-label="声伴账号"><img src="/assets/brand/logo.png" width="120" height="47" alt="声伴" /></a>
    <h1 id="ch-page-title" tabindex="-1">孩子管理</h1>
    <div class="ch-header-links">${button("back", `${icon("caret-left")}返回`, busy(state), "ch-back")}
      <a href="/account?next=/children" class="ch-account-link" data-leave>
        ${icon("user-circle")}<span>账号</span></a></div></header>
    <main id="ch-main">
      <div class="ch-page-actions">
        ${
          state.access === "ready"
            ? button(
                "refresh",
                `${icon("arrows-clockwise")}重新读取`,
                busy(state) || !state.online,
                "ch-quiet",
              )
            : ""
        }</div>
      ${
        !state.online
          ? `<div class="ch-offline" role="status">${icon("wifi-slash")}网络已断开。
        当前资料可能已过期；草稿保留在本页，恢复网络后请重新核对或查询原操作。</div>`
          : ""
      }
      ${!state.storageAvailable ? '<div class="ch-offline" role="status">浏览器无法保存待确认操作标识，请保留本页和操作标识，避免刷新。</div>' : ""}
      ${state.access === "ready" ? readyContent(state) : accessContent(state)}</main>
    ${state.access === "ready" ? familyNavigation(state) : ""}
    <footer class="ch-footer">${icon("heart")}声伴，让每一种表达都被听见。</footer></div>
    ${
      state.access === "ready" && state.modal
        ? `<dialog class="ch-dialog" id="ch-dialog"
      aria-labelledby="ch-dialog-title" aria-describedby="ch-dialog-description">${dialogContent(state)}</dialog>`
        : ""
    }`;
  document.querySelector<HTMLDialogElement>("#ch-dialog")?.showModal();
  const target = focus
    ? document.querySelector<HTMLElement>(focus)
    : previous
      ? document.getElementById(previous.id)
      : null;
  if (target && !target.hasAttribute("disabled")) {
    target.focus({ preventScroll: true });
    if (
      !focus &&
      previous &&
      previous.start !== null &&
      previous.end !== null &&
      (target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement)
    ) {
      try {
        target.setSelectionRange(previous.start, previous.end);
      } catch {
        target.focus({ preventScroll: true });
      }
    }
  }
}
