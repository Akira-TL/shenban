import type { Child } from "../contracts.ts";
import { displayAge } from "../data/profile.ts";
import { busy, canEdit } from "../state.ts";
import type { ChildrenState } from "../state.ts";
import { avatar, button, escape, icon, notice, origin } from "./components.ts";

function childCard(child: Child, state: ChildrenState): string {
  const selected = child.childId === state.selectedId;
  const verified =
    selected && state.detailPhase === "ready" && state.child?.childId === child.childId;
  const editing = !canEdit(state) || busy(state);
  const age = displayAge(
    child,
    state.serverTime,
    state.context?.rules?.timezone ?? "Asia/Shanghai",
  );
  return `<li class="ch-child-card ${selected ? "is-selected" : ""}"
    data-child-card="${escape(child.childId)}" aria-current="${verified ? "true" : "false"}">
    <div class="ch-card-top">${avatar(child)}<div class="ch-card-name"><h3>${escape(child.nickname)}
      <span>${escape(age)}</span></h3>${origin(child)}<p class="ch-card-state">
      ${verified ? `${icon("check-circle")}当前儿童` : selected ? "正在核对当前儿童" : "有效监护关联"}</p></div>
      ${button(
        "select",
        verified ? "已选择" : "选择",
        busy(state) || !state.online,
        verified ? "ch-selected-button" : "ch-secondary",
        child.childId,
      )}</div>
    <div class="ch-card-actions">
      ${button("edit", `${icon("pencil-simple")}编辑档案`, editing, "ch-secondary", child.childId)}
      ${button("archive", `${icon("archive")}归档关联`, editing, "ch-quiet", child.childId)}</div></li>`;
}

export function childList(state: ChildrenState): string {
  if (state.listPhase === "loading") {
    return `<div class="ch-list-state" role="status">${icon("circle-notch")}<h3>正在读取孩子列表</h3>
      <p>只查询当前账号有权访问的档案。</p></div>`;
  }
  if (state.listPhase === "error" && !state.children.length) {
    return `<div class="ch-list-state">${icon("cloud-warning")}<h3>列表暂未读到</h3>
      ${notice(state.listNotice)}${button(
        state.hasMore ? "load-more" : "retry-list",
        state.hasMore ? "重试加载下一页" : "重新读取列表",
        !state.online,
        "ch-secondary",
      )}</div>`;
  }
  if (!state.children.length && state.hasMore) {
    return `<div class="ch-list-state"><h3>这一页暂无可显示的儿童</h3><p>列表尚未读取完，可继续查询下一页。</p>
      ${button("load-more", state.loadingMore ? "正在加载…" : "继续加载", state.loadingMore || !state.online)}</div>`;
  }
  if (!state.children.length) {
    const searching = !!state.query;
    return `<div class="ch-list-state ch-empty">${icon(searching ? "magnifying-glass" : "users-three")}
      <h3>${searching ? "没有匹配的孩子" : "还没有活动儿童档案"}</h3>
      <p>${
        searching
          ? "换一个昵称或儿童编号试试，旧儿童详情已清空。"
          : "为孩子建立独立档案，新的计划和授权从空白开始。"
      }</p>
      ${searching ? button("clear-search", "清空搜索", !state.online) : ""}</div>`;
  }
  return `<ul class="ch-child-list">${state.children.map((child) => childCard(child, state)).join("")}</ul>
    ${notice(state.listNotice)}${
      state.hasMore
        ? button(
            "load-more",
            state.loadingMore ? "正在加载…" : "加载更多孩子",
            state.loadingMore || !state.online || busy(state),
            "ch-secondary ch-more",
          )
        : '<p class="ch-list-end">已显示本次查询的全部孩子</p>'
    }`;
}

export function listPanel(state: ChildrenState): string {
  return `<section class="ch-list-panel" aria-labelledby="ch-list-title" aria-busy="${state.listPhase === "loading"}">
    <div class="ch-section-title"><h2 id="ch-list-title">我的孩子</h2>
      <span>${state.children.length ? `已载入${state.children.length}位` : "监护关联"}</span></div>
    <form id="ch-search-form" role="search" class="ch-search">
      <label class="ch-sr-only" for="ch-search">搜索昵称或儿童编号</label>
      ${icon("magnifying-glass")}<input id="ch-search" name="q" type="search" value="${escape(state.search)}"
      placeholder="搜索昵称或儿童编号" autocomplete="off" ${busy(state) ? "disabled" : ""} />
      <button type="submit" class="ch-search-button" ${!state.online || busy(state) ? "disabled" : ""}>
        搜索</button></form>
    <div id="ch-list-content">${childList(state)}</div>
    <a class="ch-primary ch-add" data-leave href="/onboarding?role=child&returnTo=children"
      ${busy(state) ? 'aria-disabled="true" tabindex="-1"' : ""}>${icon("plus")}添加孩子</a>
    <p class="ch-help">每位孩子拥有独立档案。选择孩子不会新建、复制计划或改变授权。</p></section>`;
}
