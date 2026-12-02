import type { SceneWorkspace } from "./workspace.ts";
import type { Draft } from "../state.ts";
import type { Scene } from "./contracts.ts";

export function byId<T extends HTMLElement>(id: string): T {
  const node = document.getElementById(id);
  if (!node) throw new Error("表达首页缺少控件 " + id);
  return node as T;
}

function label(id: string, value: string): void {
  const node = byId(id);
  node.textContent = value;
  node.hidden = !value;
}

const phraseIcons: ReadonlyMap<string, string> = new Map([
  ["我想喝水", "pint-glass"],
  ["我想上厕所", "toilet"],
  ["我有点累", "smiley"],
  ["我想玩这个", "sparkle"],
  ["我想休息", "bed"],
  ["请帮帮我", "hand-heart"],
  ["我不舒服", "thermometer"],
]);

function phraseButton(text: string, index: number): HTMLButtonElement {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "phrase-button scene-phrase";
  button.dataset.tone = String(index % 4);
  button.dataset.phrase = text;
  const icon = document.createElement("i");
  icon.className = "ph-duotone ph-" + (phraseIcons.get(text) ?? "chat-circle-dots");
  icon.setAttribute("aria-hidden", "true");
  const words = document.createElement("span");
  words.textContent = text;
  button.append(icon, words);
  return button;
}

function option(scene: Scene): HTMLLabelElement {
  const row = document.createElement("label");
  const radio = document.createElement("input");
  radio.type = "radio";
  radio.name = "scene-candidate";
  radio.value = scene.sceneId;
  const words = document.createElement("span");
  words.textContent = scene.source === "custom" ? scene.name + "（自建）" : scene.name;
  row.append(radio, words);
  return row;
}

export function mountSceneView(
  work: SceneWorkspace,
  idle: () => boolean,
  say: (draft: Draft) => void,
) {
  const dialog = byId<HTMLDialogElement>("scene-dialog");
  const name = byId<HTMLInputElement>("scene-name");
  const lines = byId<HTMLTextAreaElement>("scene-lines");
  const form = byId<HTMLFormElement>("scene-form");
  const choose = byId<HTMLButtonElement>("scene-choose");
  const manage = byId<HTMLButtonElement>("scene-manage");
  const reload = byId<HTMLButtonElement>("scene-reload");
  const options = byId("scene-options");
  const controls = dialog.querySelectorAll<HTMLButtonElement>("[data-scene-action]");
  let shownScenes: readonly Scene[] | null = null;
  let shownPhrases: readonly string[] | undefined;
  let shownBasic: readonly string[] | undefined;
  let panel = work.panel;

  function submit(): void {
    if (!idle()) return;
    if (work.panel === "choose") work.use();
    else {
      work.input(name.value, lines.value);
      void work.save();
    }
  }
  choose.addEventListener("click", () => {
    if (idle()) work.open();
  });
  manage.addEventListener("click", () => {
    if (idle()) work.open();
  });
  reload.addEventListener("click", () => void work.refresh());
  dialog.addEventListener("cancel", (event) => {
    event.preventDefault();
    work.cancel();
  });
  options.addEventListener("change", (event) => {
    if (event.target instanceof HTMLInputElement) work.select(event.target.value);
  });
  form.addEventListener("input", () => work.input(name.value, lines.value));
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    submit();
  });
  for (const button of controls)
    button.addEventListener("click", () => {
      const action = button.dataset.sceneAction;
      if (action === "submit") submit();
      else if (action === "cancel") work.cancel();
      else if (action === "rebase") void work.reviewConflict();
      else if (action === "create" || action === "update" || action === "delete") work.edit(action);
    });
  for (const id of ["scene-phrases", "scene-basic-list"]) {
    byId(id).addEventListener("click", async (event) => {
      const button =
        event.target instanceof Element
          ? event.target.closest<HTMLButtonElement>("button[data-phrase]")
          : null;
      const text = button?.dataset.phrase;
      const basic = id === "scene-basic-list";
      if (!text || !idle()) return;
      const scope = work.scope;
      const draft = await work.usePhrase(text, basic);
      if (draft && work.scope === scope && idle() && work.phrase(text, basic)) say(draft);
    });
  }

  return function render(): void {
    const enabled = work.available && idle() && !work.busy;
    choose.disabled = manage.disabled = !enabled || !work.scenes.length;
    byId("scene-current").textContent = work.active?.name ?? "交流场景";
    const opened = work.panel !== "closed";
    label("scene-status", opened ? "" : work.notice || (work.busy ? "正在读取交流场景…" : ""));
    reload.hidden = opened || !work.scope || work.busy || !work.notice;
    if (shownPhrases !== work.active?.phrases) {
      shownPhrases = work.active?.phrases;
      byId("scene-phrases").replaceChildren(...(shownPhrases ?? []).map(phraseButton));
    }
    if (shownBasic !== work.basic) {
      shownBasic = work.basic;
      byId("scene-basic-list").replaceChildren(...work.basic.map(phraseButton));
      byId("scene-basic").hidden = !work.basic.length;
    }
    document.querySelectorAll<HTMLButtonElement>(".scene-phrase").forEach((button) => {
      button.disabled = !enabled;
    });
    if (!opened) {
      if (dialog.open) dialog.close();
      if (panel !== "closed" || !work.available) {
        name.value = lines.value = "";
        options.replaceChildren();
        shownScenes = null;
        for (const id of [
          "scene-original",
          "scene-preview",
          "scene-delete-text",
          "scene-dialog-status",
        ])
          label(id, "");
      }
      panel = work.panel;
      return;
    }
    const picking = work.panel === "choose";
    const removing = work.panel === "delete";
    const locked = work.pending !== null || work.busy;
    byId("scene-dialog-title").textContent = picking
      ? "交流场景"
      : removing
        ? "删除场景"
        : work.base
          ? "编辑交流场景"
          : "新增交流场景";
    byId("scene-picker").hidden = !picking;
    form.hidden = work.panel !== "edit";
    if (shownScenes !== work.scenes) {
      shownScenes = work.scenes;
      options.replaceChildren(...work.scenes.map(option));
    }
    options.querySelectorAll<HTMLInputElement>("input").forEach((radio) => {
      radio.checked = radio.value === work.candidate;
      radio.disabled = locked;
    });
    label("scene-preview", picking && work.chosen ? work.chosen.phrases.join(" · ") : "");
    label("scene-dialog-status", work.busy ? "正在核对场景…" : work.notice);
    label("scene-delete-text", removing ? `删除“${work.base?.name ?? ""}”及其中的短语？` : "");
    label(
      "scene-original",
      !picking && work.base
        ? `打开的版本 ${work.base.revision} · ${work.base.name}：${work.base.phrases.join(" / ")}`
        : "",
    );
    label(
      "scene-public-hint",
      !work.canManage
        ? "系统场景只读。进入有权使用的儿童工作区可以新增自己的场景。"
        : work.chosen?.source === "system"
          ? "这是系统场景。你可以新增自己的场景和表达。"
          : "",
    );
    if (name.value !== work.name) name.value = work.name;
    if (lines.value !== work.lines) lines.value = work.lines;
    name.disabled = lines.disabled = locked;
    for (const button of controls) {
      const action = button.dataset.sceneAction;
      button.disabled = work.busy;
      if (action === "create") button.hidden = !work.canManage;
      if (action === "update" || action === "delete")
        button.hidden = !work.canManage || work.chosen?.source !== "custom";
      if (action === "cancel") {
        button.disabled = false;
        button.textContent = work.pending ? "返回对话" : "取消";
      }
      if (action === "rebase") button.hidden = !work.conflict;
      if (action === "submit") {
        button.disabled = work.busy || work.conflict || (picking && !work.chosen);
        button.textContent = work.pending?.confirmed
          ? "重新读取清单"
          : work.pending
            ? "重试原提交"
            : picking
              ? "使用此场景"
              : removing
                ? "确认删除"
                : "保存场景";
      }
    }
    if (!dialog.open) dialog.showModal();
    if (panel !== work.panel) (work.panel === "edit" ? name : byId("scene-dialog-title")).focus();
    panel = work.panel;
  };
}
