import type { OnboardingState } from "../state.ts";
import { button, escape, icon } from "./components.ts";

export function dialogContent(state: OnboardingState): string {
  const modal = state.modal;
  if (!modal) return "";
  if (modal.kind === "document") {
    const document = state.context?.documents[modal.index];
    if (!document) return "";
    return `<header class="dialog-header"><h2 id="dialog-title">${escape(document.title)}</h2>
      <button type="button" class="icon-button" data-action="close-modal" aria-label="关闭文档并返回">
        ${icon("x")}</button></header>
      <p class="quiet">文档版本：${escape(state.context?.policyVersion ?? "未提供")}</p>
      <div class="document-text">${escape(document.text)}</div>
      <footer class="dialog-footer">${button("close-modal", "已阅读，返回")}
        <p class="quiet">返回不会勾选任何同意选项。</p></footer>`;
  }
  if (modal.kind === "cancel") {
    return `<h2 id="dialog-title">暂不创建档案？</h2><p>本次不会提交儿童资料。
      已填写内容保留在当前页面内存中，离开或刷新后清除。</p>
      <div class="dialog-actions">${button("confirm-cancel", "返回欢迎页")}
      ${button("close-modal", "继续填写", false, true)}</div>`;
  }
  const features = {
    expression: {
      title: "随时表达",
      text: "写下想说的话，或选择快捷短语。核对内容后，再由你主动决定是否播报。",
      icon: "music-note",
    },
    training: {
      title: "趣味训练",
      text: "按实际开放的课程与计划进行练习，随时可以暂停或休息。练习内容与进度以服务提供的结果为准。",
      icon: "sparkle",
    },
    story: {
      title: "互动故事",
      text: "在已开放的绘本与情景内容中探索。未开放的内容会说明原因，不影响基础文字表达。",
      icon: "book-open-text",
    },
  } as const;
  const feature = features[modal.feature];
  return `<span class="dialog-feature-icon">${icon(feature.icon)}</span>
    <h2 id="dialog-title">${feature.title}</h2><p>${feature.text}</p>
    <div class="dialog-actions">${button("close-modal", "返回，准备开始")}</div>`;
}
