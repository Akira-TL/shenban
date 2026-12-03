import { experiences, microphonePurpose } from "../destinations.ts";
import type { OnboardingState } from "../state.ts";
import { button, escape, icon } from "./components.ts";

export function dialogContent(state: OnboardingState): string {
  const modal = state.modal;
  if (!modal) return "";
  if (modal.kind === "document") {
    const document = state.context?.documents[modal.index];
    if (!document) return "";
    return `<header class="dialog-header"><h2 id="dialog-title" tabindex="-1">${escape(document.title)}</h2>
      <button type="button" class="icon-button" data-action="close-modal" aria-label="关闭文档并返回">
        ${icon("x")}</button></header>
      <p class="quiet">文档版本 ${escape(state.context?.policyVersion ?? "未提供")}</p>
      <div class="document-text">${escape(document.text)}</div>
      <footer class="dialog-footer">${button("close-modal", "已阅读，返回")}</footer>`;
  }
  if (modal.kind === "cancel") {
    return `<h2 id="dialog-title" tabindex="-1">暂不创建档案？</h2><p>
      已填写内容保留在当前页面内存中，离开或刷新后清除。</p>
      <div class="dialog-actions">${button("confirm-cancel", "返回欢迎页")}
      ${button("close-modal", "继续填写", false, true)}</div>`;
  }
  if (modal.kind === "data-use") {
    const context = state.context;
    const official =
      context?.available && context.dataOrigin === "real" && context.documents.length > 0;
    return `<header class="dialog-header"><h2 id="dialog-title" tabindex="-1">数据使用说明</h2>
      <button type="button" class="icon-button" data-action="close-modal" aria-label="关闭说明">
        ${icon("x")}</button></header>
      <dl class="purpose-details">
        <dt>必要服务</dt><dd>使用本次填写的资料创建儿童档案、建立监护关系并提供基础表达服务。</dd>
        <dt>可选用途</dt><dd>模型改进单独选择，默认关闭。个人声线需在对应服务中另行授权。</dd>
        <dt>查看与撤回</dt><dd>建档后，监护人可在「家庭与授权」查看同意记录和可撤回的用途。</dd>
        <dt>保留期限</dt><dd>${
          official
            ? "具体期限和处理范围见授权页上当前提供的正式文档。"
            : "正式保留期限和完整法律文本待服务提供。"
        }</dd>
      </dl>
      ${
        context?.dataOrigin === "synthetic"
          ? '<p class="quiet">当前仅适用服务端提供的合成资料测试说明，请勿填写真实儿童资料。</p>'
          : ""
      }
      ${button("close-modal", "返回授权页")}`;
  }
  const busy = state.busy !== null || state.navigating || !state.online;
  if (modal.kind === "microphone") {
    const available = state.child?.capabilities.includes("expression.audio") ?? false;
    return `<span class="dialog-feature-icon">${icon("microphone")}</span>
      <h2 id="dialog-title" tabindex="-1">麦克风用途说明</h2>
      <ul class="microphone-purpose">${microphonePurpose.map((line) => `<li>${line}</li>`).join("")}</ul>
      ${available ? "" : '<p class="quiet">当前档案的录音服务暂不可用。</p>'}
      <div class="dialog-actions">
        ${available ? button("enter-recording", busy ? "正在核对工作区…" : "继续到录音入口", busy) : ""}
        ${button("enter", "先用文字表达", busy, available)}
        ${button("close-modal", "返回", state.busy === "opening", true)}
      </div>`;
  }
  const feature = experiences[modal.feature];
  return `<h2 id="dialog-title" tabindex="-1">选择第一个体验</h2>
    <fieldset class="experience-options" ${busy ? "disabled" : ""}>
      <legend class="sr-only">选择体验内容</legend>
      ${Object.entries(experiences)
        .map(
          ([id, option]) => `<label>
        <input type="radio" name="experience" value="${id}" ${id === modal.feature ? "checked" : ""} />
        <span class="feature-icon">${icon(option.icon)}</span>
        <span><strong>${option.title}</strong><span>${option.description}</span></span>
      </label>`,
        )
        .join("")}
    </fieldset>
    <div class="dialog-actions">
      ${button("enter-experience", state.busy === "opening" ? "正在核对工作区…" : `进入${feature.title}`, busy)}
      ${button("close-modal", "稍后选择", state.busy === "opening", true)}
    </div>`;
}
