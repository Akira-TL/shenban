import { familyToday } from "../../onboarding/profile.ts";
import { busy, canEdit } from "../state.ts";
import type { ChildrenState, Editor } from "../state.ts";
import { avatar, button, escape, icon, notice } from "./components.ts";

function fieldError(editor: Editor, field: string): string {
  const errors = editor.errors.filter((error) => error.field.replace(/^profile\./, "") === field);
  return `<p class="ch-field-error" id="ch-${field}-error" ${errors.length ? "" : "hidden"}>
    ${escape(errors.map((error) => error.message).join("；"))}</p>`;
}

function invalid(editor: Editor, field: string): string {
  return String(editor.errors.some((error) => error.field.replace(/^profile\./, "") === field));
}

function avatarPreview(editor: Editor): string {
  if (editor.avatarMode === "selected" && editor.avatar) {
    return `<img class="ch-edit-avatar" src="${escape(editor.avatar.previewUrl)}"
      alt="待保存头像预览" width="80" height="80" />`;
  }
  if (editor.avatarMode === "default") {
    return '<img class="ch-edit-avatar" src="/assets/brand/companion.png" alt="声伴默认头像预览" width="80" height="80" />';
  }
  return avatar(editor.original, "ch-edit-avatar");
}

function editorDialog(state: ChildrenState): string {
  const editor = state.editor;
  if (!editor) return "";
  const { draft } = editor;
  const locked = !!state.pending || busy(state);
  const rules = state.context?.rules;
  const disabled = locked ? "disabled" : "";
  const limit = rules?.nicknameLimit;
  const today = rules ? familyToday(state.serverTime, rules.timezone) : "";
  const ageLabel = rules ? `${rules.minAge}—${rules.maxAge}周岁` : "规则尚未读到";
  return `<header class="ch-dialog-heading"><div><span class="ch-kicker">独立档案 · 版本${editor.original.revision}</span>
      <h2 id="ch-dialog-title" tabindex="-1">编辑儿童档案</h2></div>
      ${button("close-dialog", icon("x"), busy(state), "ch-icon ch-close")}</header>
    <p class="ch-dialog-intro" id="ch-dialog-description">正在编辑${escape(editor.original.nickname)}。
      头像和资料只有主动保存后才提交。</p>
    ${notice(editor.notice, "ch-editor-notice")}
    ${
      editor.conflicted
        ? `<div class="ch-conflict"><h3>档案已发生变化</h3>
      <p>本次基于版本${editor.original.revision}，服务器最新版本${editor.currentRevision ?? "尚待查询"}。
        原草稿保留，未覆盖服务器资料。</p>
      ${
        editor.latest
          ? `<dl><div><dt>最新昵称</dt><dd>${escape(editor.latest.nickname)}</dd></div>
        <div><dt>最新生日或年龄</dt>
          <dd>${escape(editor.latest.birthDate ?? `${editor.latest.ageYears ?? "未填写"}岁`)}</dd></div></dl>
        ${button("rebase-editor", "采用最新版本继续编辑，保留这份草稿", locked, "ch-secondary")}`
          : button("read-latest", "读取最新版本作比较", locked, "ch-secondary")
      }</div>`
        : ""
    }
    <form id="ch-edit-form" novalidate><fieldset ${disabled}>
      <legend class="ch-sr-only">儿童基本资料</legend>
      <div class="ch-avatar-editor">${avatarPreview(editor)}<div>
        ${button("pick-avatar", `${icon("image")}选择头像`, locked, "ch-secondary")}
        ${button("default-avatar", "恢复默认头像", locked, "ch-quiet")}<p class="ch-help">照片先预览，保存时才上传。</p></div></div>
      <div class="ch-field"><label for="ch-nickname">儿童昵称 <span aria-hidden="true">*</span></label>
        <input id="ch-nickname" name="nickname" type="text" value="${escape(draft.nickname)}"
          required autocomplete="off"
          aria-invalid="${invalid(editor, "nickname")}" aria-describedby="ch-nickname-hint ch-nickname-error" />
        <div class="ch-field-hint" id="ch-nickname-hint"><span>
          ${limit ? `去首尾空白后1—${limit}个字符，不会自动截断。` : "按服务端规则校验。"}</span>
          <span id="ch-nickname-count">${Array.from(draft.nickname.normalize("NFC").trim()).length}
            ${limit ? `/${limit}` : ""}</span></div>
        ${fieldError(editor, "nickname")}</div>
      <fieldset class="ch-age-mode"><legend>年龄填写方式</legend><div class="ch-choice-row">
        <label><input type="radio" name="ageMode" value="birthDate"
          ${draft.ageMode === "birthDate" ? "checked" : ""} />出生日期</label>
        <label><input type="radio" name="ageMode" value="ageYears"
          ${draft.ageMode === "ageYears" ? "checked" : ""} />仅填写年龄</label></div></fieldset>
      <div class="ch-field">${
        draft.ageMode === "birthDate"
          ? `<label for="ch-birthDate">出生日期 <span aria-hidden="true">*</span></label>
        <input id="ch-birthDate" name="birthDate" type="date" value="${escape(draft.birthDate)}"
          ${today ? `max="${today}"` : ""}
          required aria-invalid="${invalid(editor, "birthDate")}" aria-describedby="ch-age-hint ch-birthDate-error" />
        ${fieldError(editor, "birthDate")}`
          : `<label for="ch-ageYears">年龄 <span aria-hidden="true">*</span></label>
        <div class="ch-age-input"><input id="ch-ageYears" name="ageYears" type="text" inputmode="numeric"
          value="${escape(draft.ageYears)}" required aria-invalid="${invalid(editor, "ageYears")}"
          aria-describedby="ch-age-hint ch-ageYears-error" /><span>周岁</span></div>
        ${fieldError(editor, "ageYears")}`
      }<p class="ch-field-hint" id="ch-age-hint">${ageLabel}。
        ${draft.ageMode === "birthDate" ? "按家庭时区计算年龄。" : "保存后将仅保留年龄，不再使用原出生日期。"}</p></div>
      <fieldset class="ch-gender"><legend>性别</legend><div class="ch-choice-row">
        ${(
          [
            ["boy", "男孩"],
            ["girl", "女孩"],
            ["undisclosed", "不透露"],
          ] as const
        )
          .map(
            ([value, label]) =>
              `<label><input type="radio" name="gender" value="${value}"
                ${draft.gender === value ? "checked" : ""} />${label}</label>`,
          )
          .join("")}
        </div>${fieldError(editor, "gender")}</fieldset>
      ${fieldError(editor, "avatarAssetId")}
    </fieldset><footer class="ch-dialog-actions">
      ${button("close-dialog", state.pending ? "收起，保留待确认操作" : "取消", busy(state), "ch-secondary")}
      <button type="submit" class="ch-primary" ${!canEdit(state) || editor.conflicted || locked ? "disabled" : ""}>
        ${state.writePhase === "sending" ? "正在保存…" : "保存档案"}</button></footer></form>
    ${state.pending ? '<p class="ch-help">收起窗口不会取消已提交操作，结果仍需查询。</p>' : ""}`;
}

function archiveDialog(state: ChildrenState): string {
  const value = state.archive;
  if (!value) return "";
  const locked = !!state.pending || busy(state);
  return `<header class="ch-dialog-heading"><div><span class="ch-kicker">仅影响你本人的关联</span>
    <h2 id="ch-dialog-title" tabindex="-1">归档与${escape(value.child.nickname)}的关联？</h2></div>
    ${button("close-dialog", icon("x"), busy(state), "ch-icon ch-close")}</header>
    <div class="ch-archive-explanation" id="ch-dialog-description">${icon("archive")}
      <p>归档后，这位孩子不再出现在你的活动列表。儿童档案、原计划和授权记录仍保留，其他有效监护人的访问不受影响。</p>
      <p>这是本人关联归档，不是删除儿童资料。</p>
      ${
        state.context?.rules
          ? `<p>${
              state.context.rules.allowLastArchive
                ? "当前服务规则允许归档最后一位关联，归档后显示无儿童空态。"
                : "当前服务规则要求保留至少一位活动关联，是否可归档由服务端核对。"
            }</p>`
          : ""
      }
      </div>${notice(value.notice, "ch-archive-notice")}
    ${
      value.conflicted
        ? `<div class="ch-conflict"><h3>档案或关联版本已变化</h3>
      <p>本次基于版本${value.child.revision}，最新版本${value.currentRevision ?? "尚待查询"}。原归档理由保留。</p>
      ${
        value.latest
          ? `<p>最新儿童：${escape(value.latest.nickname)}，版本${value.latest.revision}。</p>
        ${button("rebase-archive", "采用最新版本继续归档", locked, "ch-secondary")}`
          : button("read-archive-latest", "重新核对当前儿童版本", locked, "ch-secondary")
      }</div>`
        : ""
    }
    <form id="ch-archive-form" novalidate><div class="ch-field">
      <label for="ch-archive-reason">归档理由 <span aria-hidden="true">*</span></label>
      <textarea id="ch-archive-reason" name="reason" rows="3" required ${locked ? "disabled" : ""}
        aria-invalid="${!!value.reasonError}"
        aria-describedby="ch-reason-hint ch-reason-error">${escape(value.reason)}</textarea>
      <p class="ch-field-error" id="ch-reason-error" ${value.reasonError ? "" : "hidden"}>
        ${escape(value.reasonError ?? "")}</p>
      <p class="ch-field-hint" id="ch-reason-hint">请填写本次归档的原因，确认前不会提交。</p></div>
      <footer class="ch-dialog-actions">${button("close-dialog", state.pending ? "收起，保留待确认操作" : "取消", busy(state))}
        <button type="submit" class="ch-danger" ${!canEdit(state) || value.conflicted || locked ? "disabled" : ""}>
        ${state.writePhase === "sending" ? "正在归档…" : "确认归档本人关联"}</button></footer></form>
      ${state.pending ? '<p class="ch-help">收起窗口不代表归档未发生，请继续查询原操作。</p>' : ""}`;
}

export function dialogContent(state: ChildrenState): string {
  if (state.modal === "edit") return editorDialog(state);
  if (state.modal === "archive") return archiveDialog(state);
  if (state.modal === "discard") {
    return `<header class="ch-dialog-heading"><h2 id="ch-dialog-title" tabindex="-1">放弃尚未提交的修改？</h2></header>
      <p class="ch-dialog-intro" id="ch-dialog-description">这份草稿仅保存在当前页面。
        放弃后将关闭本地修改，儿童档案仍以服务器记录为准。</p>
      <footer class="ch-dialog-actions">${button("keep-editing", "继续编辑", false, "ch-secondary")}
        ${button("discard-draft", "放弃草稿并继续", false, "ch-danger")}</footer>`;
  }
  return "";
}
