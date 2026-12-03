import { preview, readDirectory, select, VoiceError } from "./api.ts";
import { isVoiceAvailable, savedVoice, type Voice, type VoiceDirectory } from "./contracts.ts";
import { guardianControls } from "./intro.ts";
import { findStandardPreset } from "./presets.ts";
import { action, anchor, audioState, message, node, panel } from "./ui.ts";
import type { Page } from "./ui.ts";

function voiceVersionKey(voice: Voice): string {
  return `${voice.voiceId}:${voice.versionId}`;
}

async function reconcileSave(page: Page, voice: Voice, error: unknown): Promise<void> {
  if (
    page.signal.aborted ||
    !(error instanceof VoiceError) ||
    (error.status !== 0 && error.status < 500 && ![403, 404, 409].includes(error.status))
  )
    throw error;
  const latest = await readDirectory(page.workspace, page.signal).catch(() => null);
  if (!latest || page.signal.aborted) throw error;
  const key = voiceVersionKey(voice);
  showDirectory(page, latest, key);
  const saved = savedVoice(latest);
  if (saved && key === voiceVersionKey(saved)) {
    page.status.textContent = `已核对当前默认声音「${saved.label}」。`;
  } else if (error.status === 409) {
    page.status.textContent = "声音目录或默认声音已更新，请核对后再确定使用。";
  } else throw error;
}

function showDirectory(page: Page, directory: VoiceDirectory, draftKey?: string): void {
  const groups = { personal: panel("我的专属声音"), preset: panel("普通话预设") };
  const presets = directory.voices.filter((voice) => voice.kind === "preset");
  const standard = findStandardPreset(presets);
  let persisted = savedVoice(directory);
  let selected =
    directory.voices.find(
      (voice) => voiceVersionKey(voice) === draftKey && isVoiceAvailable(voice),
    ) ?? persisted;
  let latestRevision = directory.revision;
  const radios = new Map<Voice, HTMLInputElement>();
  const explanation = node("p", "试听使用同一句话「你好，我是声伴。」");
  if (!directory.voices.some((voice) => voice.kind === "personal")) {
    groups.personal.append(
      node("p", "专属声音将在生成、安全验证和监护人启用后开放。", "voice-empty"),
    );
  }
  if (presets.length === 0) {
    groups.preset.append(node("p", "当前目录暂无普通话预设。", "voice-empty"));
  }
  const recovery = node("div");
  recovery.hidden = !directory.selectedVoiceId || Boolean(persisted);
  recovery.append(node("p", "已保存的默认声线当前不可用，请选择新的播报声音。"));
  if (isVoiceAvailable(standard)) {
    recovery.append(
      action("改选标准音色", () => {
        page.audio.stop();
        restore(standard);
        page.status.textContent = "已选择标准音色，请点确定使用保存。";
      }),
    );
  }
  groups.preset.append(recovery);
  for (const voice of directory.voices) {
    const row = node("div", undefined, "voice-option");
    const label = node("label", undefined, "voice-choice");
    const radio = node("input");
    const ready = isVoiceAvailable(voice);
    radio.type = "radio";
    radio.name = "selected-voice";
    radio.disabled = !ready;
    radio.checked = selected === voice;
    radio.addEventListener("change", () => {
      if (radio.checked) {
        restore(voice);
        page.status.textContent = "";
      }
    });
    radios.set(voice, radio);
    const name = node(
      "strong",
      voice.kind === "personal" ? `${voice.label} · 版本 ${voice.version}` : voice.label,
    );
    const caption = node("div");
    caption.append(name);
    if (!ready) caption.append(node("p", voice.disabledReason || "当前声音尚不可用。"));
    label.append(radio, caption);
    const listen = action("试听", () => {
      page.status.textContent = "";
      void page.audio
        .render(voiceVersionKey(voice), voice.label, page.signal, (signal) =>
          preview(page.workspace, voice, signal),
        )
        .catch((error: unknown) => {
          if (!page.signal.aborted) page.status.textContent = `${message(error)} 可再次点按试听。`;
        });
    });
    listen.setAttribute("aria-label", `试听${name.textContent}`);
    listen.disabled = !ready;
    row.append(label, listen);
    if (directory.canManage) {
      const controls = guardianControls(page, voice);
      if (controls) row.append(controls);
    }
    groups[voice.kind].append(row);
  }
  const restore = (voice: Voice | undefined) => {
    selected = voice;
    for (const [option, radio] of radios) radio.checked = option === voice;
    save.disabled = !voice;
  };
  const actions = node("div", undefined, "voice-actions");
  const cancel = action("取消本次选择", () => {
    page.audio.stop();
    restore(persisted);
    page.status.textContent = "";
  });
  const save = action(
    "确定使用",
    () => {
      const voice = selected;
      if (!voice) return;
      page.audio.stop();
      void page.run(async () => {
        groups.personal.inert = groups.preset.inert = save.disabled = cancel.disabled = true;
        try {
          const result = await select(page.workspace, voice, latestRevision, page.signal);
          page.signal.throwIfAborted();
          latestRevision = result.revision;
          persisted = voice;
          recovery.hidden = true;
          page.status.textContent = `已保存默认声音「${voice.label}」。`;
        } catch (error) {
          await reconcileSave(page, voice, error);
        } finally {
          groups.personal.inert = groups.preset.inert = cancel.disabled = false;
          save.disabled = !selected;
        }
      });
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
    cancel,
    action("停止试听", () => page.audio.stop()),
    anchor("连接外接设备", `/device-search?${deviceSelection}`),
    anchor("稍后设置设备", page.origin),
  );
  page.data.replaceChildren(explanation, groups.personal, groups.preset, audioState(page), actions);
}

export async function renderSelection(page: Page): Promise<void> {
  const directory = await readDirectory(page.workspace, page.signal);
  page.signal.throwIfAborted();
  showDirectory(page, directory);
}
