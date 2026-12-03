import { displayAge } from "../data/profile.ts";
import { busy, canEdit } from "../state.ts";
import type { ChildrenState } from "../state.ts";
import { avatar, button, escape, icon, notice, origin } from "./components.ts";
import { recognitionProfilePath } from "../../recognition-profile/routes.ts";
import { fromGuardianHome, privacyEntryPath } from "../../guardian-home/routes.ts";

export function childDetail(state: ChildrenState): string {
  if (state.detailPhase === "loading") {
    return `<div class="ch-detail-placeholder" role="status">${icon("circle-notch")}<h2>正在核对儿童档案</h2>
      <p>旧儿童详情已清空，请稍候。</p></div>`;
  }
  if (state.detailPhase === "error") {
    return `<div class="ch-detail-placeholder">${icon("shield-warning")}<h2>这份档案暂时无法打开</h2>
      ${notice(state.detailNotice)}${button("retry-detail", "重新核对", !state.online || busy(state))}</div>`;
  }
  const child = state.child;
  if (!child || state.detailPhase !== "ready" || child.childId !== state.selectedId) {
    if (!state.children.length && state.listPhase !== "ready") {
      const loading = state.listPhase === "loading";
      return `<div class="ch-detail-placeholder" ${loading ? 'role="status"' : ""}>
        ${icon(loading ? "circle-notch" : "cloud-warning")}<h2>${loading ? "正在读取家庭档案" : "尚未读到儿童列表"}</h2>
        <p>${loading ? "核对完成后再选择孩子。" : "暂时无法确定当前儿童，请先重新读取列表。"}</p></div>`;
    }
    return `<div class="ch-detail-placeholder ch-family-empty"><img src="/assets/brand/companion.png"
      alt="声伴星星伙伴" width="220" height="220" /><span class="ch-kicker">一起陪伴，每一步成长</span>
      <h2>${state.children.length ? "选择一位孩子" : "从一份独立档案开始"}</h2>
      <p>${
        state.children.length
          ? "点击左侧或上方的「选择」，核对当前孩子后再继续。"
          : "这里会呈现你有权管理的孩子，不会切换到匿名录音。"
      }</p></div>`;
  }
  const timezone = state.context?.rules?.timezone ?? "Asia/Shanghai";
  const age = displayAge(child, state.serverTime, timezone);
  const gender = { boy: "男孩", girl: "女孩", undisclosed: "不透露" }[child.gender];
  const editable = canEdit(state) && !busy(state);
  const canHandOff =
    !busy(state) &&
    !state.pending &&
    state.online &&
    child.capabilities.includes("expression.text");
  return `<div class="ch-detail-ready"><div class="ch-detail-heading"><span class="ch-kicker">当前儿童档案</span>
      <span class="ch-active-label">${icon("check-circle")}已核对</span></div>
    <div class="ch-profile-hero">${avatar(child, "ch-profile-avatar")}<h2 id="ch-detail-title" tabindex="-1">
      ${escape(child.nickname)}</h2><p>${escape(age)}<span aria-hidden="true"> · </span>${gender}</p>
      ${origin(child)}</div>
    <dl class="ch-profile-facts"><div><dt>儿童编号</dt><dd class="ch-identifier">${escape(child.childId)}</dd></div>
      <div><dt>出生日期</dt><dd>${escape(child.birthDate ?? "仅填写年龄")}</dd></div>
      <div><dt>资料版本</dt><dd>${child.revision}</dd></div>
      <div><dt>资料来源</dt><dd>${child.dataOrigin === "synthetic" ? "虚构资料，仅供测试" : "儿童档案"}</dd></div></dl>
    <div class="ch-detail-actions">${button(
      "edit",
      `${icon("pencil-simple")}编辑档案`,
      !editable,
      "ch-secondary",
      child.childId,
    )}${button(
      "archive",
      `${icon("archive")}归档我的关联`,
      !editable,
      "ch-quiet",
      child.childId,
    )}<button id="ch-training-limit-open" class="ch-secondary" type="button"
      data-action="training-limit" data-child-id="${escape(child.childId)}"
      aria-haspopup="dialog" aria-controls="ch-training-limit-dialog"
      ${state.online && !busy(state) && !state.pending ? "" : "disabled"}>
      ${icon("timer")}单次训练时限</button>
    <a class="ch-secondary" data-leave
      href="${escape(privacyEntryPath(child.childId, "H02", fromGuardianHome(location.search)))}"
      ${busy(state) || !state.online ? 'aria-disabled="true" tabindex="-1"' : ""}>
      查看档案删除影响</a>
    <a class="ch-secondary" data-leave
      href="/family?childId=${encodeURIComponent(child.childId)}"
      ${busy(state) || !state.online ? 'aria-disabled="true" tabindex="-1"' : ""}>
      ${icon("users")}家庭与授权</a>
    <a class="ch-secondary" data-leave href="/expression-records?childId=${encodeURIComponent(child.childId)}"
      ${busy(state) || !state.online ? 'aria-disabled="true" tabindex="-1"' : ""}>
      ${icon("list-bullets")}表达记录</a>
    ${
      child.capabilities.includes("expression.text")
        ? `<a class="ch-secondary" data-leave href="${recognitionProfilePath(child.childId)}"
          ${busy(state) || !state.online ? 'aria-disabled="true" tabindex="-1"' : ""}>
          ${icon("waveform")}语音档案</a>`
        : ""
    }</div>
    <a class="ch-primary ch-expression" data-leave href="/?childId=${encodeURIComponent(child.childId)}"
      ${busy(state) || !state.online ? 'aria-disabled="true" tabindex="-1"' : ""}>
      ${icon("chat-circle-dots")}为这位孩子继续表达${icon("arrow-right")}</a>
    <button class="ch-secondary" type="button" data-child-mode="${escape(child.childId)}"
      ${canHandOff ? "" : "disabled"}>
      ${icon("user-circle")}交给孩子使用</button>
    <p class="ch-help">下一页会再次核对这位孩子的权限。归档只影响你本人的关联，不会删除儿童资料。</p></div>`;
}

export function pendingPanel(state: ChildrenState): string {
  const pending = state.pending;
  if (!pending) return "";
  const writing = busy(state);
  return `<section class="ch-pending" aria-labelledby="ch-pending-title" aria-busy="${writing}">
    <div class="ch-pending-icon">${icon(writing ? "circle-notch" : "clock-clockwise")}</div><div>
      <h2 id="ch-pending-title" tabindex="-1">${
        state.writePhase === "sending"
          ? "正在提交，请等待明确回执"
          : state.writePhase === "querying"
            ? "正在查询原操作"
            : "有一笔操作结果尚待确认"
      }</h2>
      <p>${pending.action === "archive" ? "归档关联" : "编辑档案"}的结果以服务器回执为准。
        查询不到记录也不表示操作已取消。</p>
      <p class="ch-reference">操作标识：${escape(pending.operationId)}</p>
      ${notice(state.pendingNotice)}
      <div class="ch-pending-actions">${button(
        "query-operation",
        "查询原操作结果",
        writing || !state.online,
        "ch-secondary",
      )}${
        state.transaction
          ? button("retry-operation", "重试原操作", writing || !state.online, "ch-quiet")
          : ""
      }${
        state.transaction && (state.editor || state.archive)
          ? button("view-pending-draft", "查看原草稿", writing, "ch-quiet")
          : ""
      }</div>
      ${
        state.transaction
          ? '<p class="ch-help">原草稿和请求键仍保留在本页内存，重试不会另建操作。</p>'
          : '<p class="ch-help">草稿未写入浏览器存储，刷新后无法从本页重发原内容。请继续查询并保留原操作标识。</p>'
      }
    </div></section>`;
}
