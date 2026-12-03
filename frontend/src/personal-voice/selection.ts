import { preview, readDirectory, select } from "./api.ts";
import type { Voice } from "./contracts.ts";
import { guardianControls } from "./intro.ts";
import { action, anchor, audioState, node, panel } from "./ui.ts";
import type { Page } from "./ui.ts";

export async function renderSelection(page: Page): Promise<void> {
  const directory = await readDirectory(page.workspace, page.signal);
  const choices = panel();
  const current = directory.voices.find(
    (voice) =>
      voice.voiceId === directory.selectedVoiceId &&
      voice.versionId === directory.selectedVoiceVersion,
  );
  let selected = directory.selectionAvailable ? current : undefined;
  let latestRevision = directory.revision;
  let persisted = selected;
  const radios = new Map<string, HTMLInputElement>();
  const explanation = node("p", "试听使用同一句话「你好，我是声伴。」");
  choices.append(explanation);
  if (!directory.voices.some((voice) => voice.kind === "personal")) {
    choices.append(node("p", "专属声音将在生成、安全验证和监护人启用后开放。", "voice-empty"));
  }
  if (directory.selectedVoiceId && !directory.selectionAvailable) {
    choices.append(node("p", "已保存的默认声线当前不可用，可以主动改用可用预设。"));
  }
  for (const voice of directory.voices) {
    const row = node("div", undefined, "voice-option");
    const label = node("label", undefined, "voice-choice");
    const radio = node("input");
    const available = voice.status === "ready" && voice.enabled;
    radio.type = "radio";
    radio.name = "selected-voice";
    radio.disabled = !available;
    radio.checked = selected?.voiceId === voice.voiceId;
    radio.addEventListener("change", () => {
      if (radio.checked) {
        selected = voice;
        save.disabled = false;
        page.status.textContent = "";
      }
    });
    radios.set(voice.voiceId, radio);
    const name = node(
      "strong",
      voice.kind === "personal" ? `${voice.label} · 版本 ${voice.version}` : voice.label,
    );
    const caption = node("div");
    caption.append(name);
    if (voice.disabledReason) caption.append(node("p", voice.disabledReason));
    label.append(radio, caption);
    const listen = action("试听", () => {
      void page.audio
        .render(voice.voiceId, voice.label, page.signal, (signal) =>
          preview(page.workspace, voice, signal),
        )
        .catch((error: unknown) => {
          if (!page.signal.aborted)
            page.status.textContent = error instanceof Error ? error.message : "试听暂不可用。";
        });
    });
    listen.setAttribute("aria-label", `试听${name.textContent}`);
    listen.disabled = !available;
    row.append(label, listen);
    if (directory.canManage) {
      const controls = guardianControls(page, voice);
      if (controls) row.append(controls);
    }
    choices.append(row);
  }
  const restore = (voice: Voice | undefined) => {
    selected = voice;
    for (const [id, radio] of radios) radio.checked = id === voice?.voiceId;
    save.disabled = !voice;
  };
  const actions = node("div", undefined, "voice-actions");
  const save = action(
    "确定使用",
    (control) => {
      const voice = selected;
      if (!voice) return;
      page.audio.stop();
      void page.run(async () => {
        const result = await select(page.workspace, voice, latestRevision, page.signal);
        latestRevision = result.revision;
        persisted = voice;
        restore(voice);
        page.status.textContent = `已保存默认声音「${voice.label}」。`;
      }, control);
    },
    true,
  );
  save.disabled = !selected;
  const deviceSelection = new URLSearchParams({
    childId: page.workspace.childId,
    from: "voice-selection",
    source: page.origin.startsWith("/?") ? "C01" : "F01",
  });
  actions.append(
    save,
    action("取消本次选择", () => {
      page.audio.stop();
      restore(persisted);
      page.status.textContent = "";
    }),
    action("停止试听", () => page.audio.stop()),
    anchor("连接外接设备", `/device-search?${deviceSelection}`),
    anchor("稍后设置设备", page.origin),
  );
  page.data.append(choices, audioState(page), actions);
}
