import "@fontsource-variable/noto-sans-sc";
import "@phosphor-icons/web/duotone/style.css";
import "./styles.css";
import { exampleRecording, recognizeWav } from "./api.ts";
import { AudioCapture } from "./audio/capture.ts";
import { StandardSpeech } from "./audio/speech.ts";
import { normalizeAudio } from "./audio/wav.ts";
import { ChildContext } from "./child-context.ts";
import { watchOfflineInvalidation } from "./child-context/offline-access.ts";
import { retryContext } from "./child-context/view.ts";
import { sceneScope } from "./expression-scenes/contracts.ts";
import { mountSceneNavigation } from "./expression-scenes/navigation.ts";
import { mountSceneView } from "./expression-scenes/view.ts";
import { SceneWorkspace } from "./expression-scenes/workspace.ts";
import "./expression-scenes/styles.css";
import "./expression-scenes/prd-mobile.css";
import { RecognitionDialog } from "./expression-recognition/dialog.ts";
import { ConfirmationControls } from "./expression-confirmation/controls.ts";
import { ExpressionEditor } from "./expression-confirmation/editor.ts";
import { PlaybackControls } from "./expression-playback/controls.ts";
import { sameId } from "./grants/api/primitives.ts";
import { ChildRecordingDialog } from "./recording-upload/index.ts";
import { beginDraft, revise } from "./state.ts";
import type { InputSource, Session } from "./state.ts";
import { elements, notify, setRecordMode, showBusy, showSession, showSpeaking } from "./view.ts";

let session: Session = { screen: "speak" };
let audioUrl: string | null = null;
let timer: number | undefined;
let operation = 0;
let request: AbortController | null = null;
let busy = false;
let speaking = false;
let recordingLoss: string | null = null;
const recorder = new AudioCapture();
const speech = new StandardSpeech();
const childContext = new ChildContext(() => {
  if (!childContext.recordingChild() && !childContext.researchAudio()) recordingLoss = null;
  void scenes.bind();
  clearSession();
  navigate(true, false);
});
const recordingChild = () => (recordingLoss ? null : childContext.recordingChild());
const researchAudio = () => !recordingLoss && childContext.researchAudio();
const currentScenes = () => sceneScope(location.search, childContext.allows("expression.phrase"));
const inputIdle = () =>
  session.screen === "speak" &&
  !busy &&
  !recorder.running &&
  !childRecording.active &&
  !recognitionDialog.active;
const scenes = new SceneWorkspace(currentScenes, () => renderScenes());
const renderScenes = mountSceneView(scenes, inputIdle, (draft) => {
  if (!inputIdle() || !childContext.allows("expression.phrase")) return;
  stopPlayback();
  confirmation.clear();
  clearAudio();
  session = draft;
  notify();
  navigate();
});
const renderNavigation = mountSceneNavigation(currentScenes, inputIdle, notify);
const recognitionDialog = new RecognitionDialog(
  (audio) => {
    if (recordingChild() !== audio.childId || (session.screen !== "speak" && !editor.recording))
      return;
    editor.clear();
    confirmation.clear();
    clearAudio();
    elements.audio.src = "/api/v1/recordings/" + audio.recordingId + "/media?purpose=service";
    session = {
      ...beginDraft(audio.text, "recognition", audio.sceneId),
      expressionSessionId: audio.expressionId,
      expressionRevision: audio.expressionRevision,
      originalText: audio.text,
      candidates: audio.candidates,
    };
    navigate();
  },
  (cancelled) => {
    if (!editor.resume()) elements.type.click();
    if (!cancelled) notify("暂未核对原识别的取消结果。可以继续打字。");
  },
  () => editor.resume(),
);
const childRecording = new ChildRecordingDialog({
  currentChildId: recordingChild,
  currentScene: () =>
    editor.recording
      ? scenes.scenes.find((scene) => scene.sceneId === editor.sceneId)
      : scenes.active,
  beforeOpen: stopPlayback,
  onText: () => {
    if (!editor.active) elements.type.click();
  },
  onPhrases: () => document.querySelector<HTMLButtonElement>("#scene-phrases button")?.focus(),
  onReturn: () => editor.resume(),
  onReady: (source) => {
    if (recordingChild() !== source.childId) return;
    if (source.sceneId) recognitionDialog.open({ ...source, sceneId: source.sceneId });
    else {
      editor.resume();
      notify("录音已保存。当前交流场景尚未载入。");
    }
  },
});

const confirmation = new ConfirmationControls({
  session: () => session,
  context: () => childContext.expressionContext(),
  local: researchAudio,
  allows: (draft) => childContext.allowsSource(draft.source),
  onCandidate: (candidate) => {
    if (session.screen !== "review" || !childContext.allowsSource(session.source)) return;
    session = { ...session, text: candidate.text, selectedCandidateId: candidate.candidateId };
    navigate(false, false);
  },
  onSaved: (saved) => {
    session = saved;
    stopPlayback();
    navigate();
    notify(saved.receipt ? "已保存确认内容。可以给对方看。" : "");
  },
  onReload: (draft) => {
    session = draft;
    navigate();
  },
});
const editor = new ExpressionEditor({
  canRecord: () => recordingChild() !== null,
  onRecord: () => void childRecording.open(),
  onEmptyExit: () => reset(),
  onAccept: (draft) => {
    if (session.screen !== "review" || !childContext.allowsSource(draft.source)) return;
    session = { ...draft, candidates: undefined, selectedCandidateId: undefined };
    notify();
    navigate();
  },
});
const playback = new PlaybackControls(
  () => (session.screen === "show" ? session : null),
  () => childContext.expressionContext(),
);

function renderContext(mode: "idle" | "recording" | "busy"): void {
  childContext.render(mode, session.screen === "speak" ? null : session.source);
  if (!recordingLoss) return;
  for (const control of [
    elements.record,
    elements.orb,
    elements.upload,
    elements.file,
    elements.example,
  ])
    control.disabled = true;
  elements.recordLabel.textContent = "录音暂不可用";
  elements.recordHint.textContent = recordingLoss;
  elements.orb.setAttribute("aria-label", "录音暂不可用");
  retryContext.hidden = false;
}

function updateInputMode(mode: "idle" | "recording" | "busy"): void {
  setRecordMode(mode);
  renderContext(mode);
  confirmation.render();
  renderScenes();
  renderNavigation();
}

function navigate(replace = false, focus = true): void {
  const path = childContext.path(session.screen === "speak" ? "/" : `/${session.screen}`);
  if (`${location.pathname}${location.search}${location.hash}` !== path) {
    if (replace) history.replaceState(null, "", path);
    else history.pushState(null, "", path);
  }
  showSession(session, elements.audio.hasAttribute("src"), focus);
  renderContext(busy ? "busy" : recorder.running ? "recording" : "idle");
  confirmation.render();
  elements.home.href = childContext.path("/");
  playback.sync();
  renderScenes();
  renderNavigation();
  if (focus) window.scrollTo({ top: 0, behavior: "instant" });
}

function stopTimer(): void {
  if (timer !== undefined) window.clearInterval(timer);
  timer = undefined;
}

function stopPlayback(): void {
  playback.clear();
  speech.stop();
  elements.audio.pause();
  speaking = false;
  showSpeaking(false);
}

function clearAudio(): void {
  const hadSource = elements.audio.hasAttribute("src");
  elements.audio.pause();
  elements.audio.removeAttribute("src");
  if (hadSource) elements.audio.load();
  if (audioUrl) URL.revokeObjectURL(audioUrl);
  audioUrl = null;
}

function releaseRecording(): void {
  operation += 1;
  recognitionDialog.suspend();
  recorder.cancel();
  stopTimer();
  request?.abort();
  request = null;
  clearAudio();
  elements.file.value = "";
  busy = false;
  showBusy(false);
}

function clearSession(): void {
  editor.clear();
  childRecording.suspend();
  confirmation.clear();
  stopPlayback();
  releaseRecording();
  session = { screen: "speak" };
  showSession(session, false, false);
  elements.draftSource.textContent = "";
  elements.editHint.textContent = "";
  delete elements.confirmed.dataset.length;
  if (elements.help.open) elements.help.close();
  notify();
  updateInputMode("idle");
}

function reset(replace = false): void {
  clearSession();
  navigate(replace);
}

function invalidateRecording(childId: string | null): void {
  const selected =
    childContext.recordingChild() ??
    childContext.expressionContext()?.childId ??
    new URLSearchParams(location.search).get("childId");
  if (recordingLoss || (childId !== null && (!selected || !sameId(childId, selected)))) return;
  const audioDraft =
    session.screen === "review" &&
    (session.source === "recognition" || session.source === "example");
  const hadRecording =
    audioDraft || childRecording.active || recognitionDialog.active || busy || recorder.running;
  const reason = childId === null ? "录音会话已变化，请重新核对。" : "必要服务授权已失效。";
  childRecording.invalidateAccess(reason);
  recordingLoss = reason;
  releaseRecording();
  if (audioDraft) {
    editor.clear();
    confirmation.clear();
    session = { screen: "speak" };
    navigate(true, false);
  } else if (!childRecording.active) editor.resume();
  updateInputMode("idle");
  if (hadRecording) notify(reason);
}

function explain(error: unknown): void {
  const message =
    error instanceof Error && /[\u3400-\u9fff]/.test(error.message)
      ? error.message
      : "这次操作没有完成，可以重试或直接打字表达";
  notify(message);
}

async function recognize(
  load: (signal: AbortSignal) => Promise<Blob>,
  source: InputSource,
): Promise<void> {
  if (busy || !researchAudio() || !childContext.allowsSource(source)) return;
  const current = ++operation;
  request?.abort();
  const controller = new AbortController();
  request = controller;
  stopTimer();
  stopPlayback();
  busy = true;
  notify();
  updateInputMode("busy");
  showBusy(true, "正在准备录音，请稍候…");
  try {
    const audio = await load(controller.signal);
    if (current !== operation || !researchAudio() || !childContext.allowsSource(source)) return;
    const wav = await normalizeAudio(audio, controller.signal);
    if (current !== operation || !researchAudio() || !childContext.allowsSource(source)) return;
    showBusy(true);
    const result = await recognizeWav(wav, controller.signal);
    if (current !== operation || !researchAudio() || !childContext.allowsSource(source)) return;
    clearAudio();
    audioUrl = URL.createObjectURL(wav);
    elements.audio.src = audioUrl;
    session = beginDraft(result.text, source, scenes.active?.sceneId);
    navigate();
  } catch (error) {
    if (current === operation && !controller.signal.aborted) explain(error);
  } finally {
    if (current === operation) {
      request = null;
      busy = false;
      showBusy(false);
      updateInputMode("idle");
    }
  }
}

async function toggleRecording(): Promise<void> {
  if (busy || !researchAudio()) return;
  if (recorder.running) {
    await recognize(() => recorder.finish(), "recognition");
    return;
  }
  const current = ++operation;
  busy = true;
  notify();
  updateInputMode("busy");
  showBusy(true, "正在打开麦克风…");
  try {
    if (!(await recorder.start()) || current !== operation) return;
    busy = false;
    showBusy(false);
    updateInputMode("recording");
    const started = Date.now();
    timer = window.setInterval(() => {
      if (current !== operation) return;
      const elapsed = Math.floor((Date.now() - started) / 1000);
      const seconds = String(Math.min(elapsed, 30)).padStart(2, "0");
      elements.recordHint.textContent = `正在录音 00:${seconds} · 点击结束`;
      if (elapsed >= 29) void recognize(() => recorder.finish(), "recognition");
    }, 1000);
  } catch (error) {
    if (current !== operation) return;
    explain(error);
    busy = false;
    showBusy(false);
    updateInputMode("idle");
  }
}

elements.record.addEventListener("click", () => void toggleRecording());
elements.orb.addEventListener("click", () => {
  if (researchAudio()) elements.record.click();
});
childRecording.bind(elements.record);
childRecording.bind(elements.orb);
elements.upload.addEventListener("click", () => {
  if (!busy && !recorder.running && researchAudio()) elements.file.click();
});
elements.file.addEventListener("change", () => {
  const file = elements.file.files?.[0];
  elements.file.value = "";
  if (!file || busy || recorder.running || !researchAudio()) return;
  if (file.size > 20_000_000) {
    notify("请选择一段30秒以内的短录音，或直接打字表达");
    return;
  }
  void recognize(() => Promise.resolve(file), "recognition");
});
elements.example.addEventListener("click", () => void recognize(exampleRecording, "example"));
elements.cancel.addEventListener("click", () => reset());
elements.type.addEventListener("click", () => {
  if (busy || recorder.running || !childContext.allows("expression.text")) return;
  confirmation.clear();
  session = beginDraft("", "typed", scenes.active?.sceneId);
  notify();
  navigate();
  editor.open(session, true);
});
elements.modifyDraft.addEventListener("click", () => {
  if (session.screen !== "review" || !childContext.allowsSource(session.source)) return;
  stopPlayback();
  editor.open(session);
});
elements.listen.addEventListener("click", () => {
  const source = elements.audio.getAttribute("src");
  if (!source || session.screen !== "review" || !childContext.allowsSource(session.source)) return;
  const current = operation;
  elements.audio.currentTime = 0;
  void elements.audio.play().catch(() => {
    if (
      current === operation &&
      session.screen === "review" &&
      source === elements.audio.getAttribute("src")
    ) {
      notify("录音暂时无法回放，可以核对文字或重新录制");
    }
  });
});
elements.edit.addEventListener("click", () => {
  if (session.screen !== "show" || !childContext.allowsSource(session.source)) return;
  stopPlayback();
  session = revise(session);
  notify();
  navigate();
  editor.open(session);
});
elements.speak.addEventListener("click", async () => {
  if (session.screen !== "show" || !childContext.allowsSource(session.source)) return;
  if (session.receipt) return void playback.toggle();
  if (speaking) {
    stopPlayback();
    return;
  }
  speaking = true;
  const current = operation;
  showSpeaking(true);
  notify();
  const ended = (): void => {
    if (current !== operation) return;
    speaking = false;
    showSpeaking(false);
  };
  try {
    await speech.play(session.text, ended, (message) => {
      if (current !== operation) return;
      ended();
      notify(message);
    });
  } catch (error) {
    if (current !== operation) return;
    ended();
    explain(error);
  }
});
elements.next.addEventListener("click", () => reset());
elements.home.addEventListener("click", (event) => {
  event.preventDefault();
  reset();
});
elements.navExpress.addEventListener("click", () => reset());
elements.navPhrases.addEventListener("click", () => {
  reset();
  const heading = document.getElementById("phrases-title");
  if (!heading) return;
  heading.tabIndex = -1;
  const behavior = window.matchMedia("(prefers-reduced-motion: reduce)").matches
    ? "auto"
    : "smooth";
  heading.scrollIntoView({ behavior, block: "start" });
  heading.focus({ preventScroll: true });
});
for (const button of [elements.navHelp, elements.helpButton]) {
  button.addEventListener("click", () => {
    if (!elements.help.open) elements.help.showModal();
  });
}
elements.closeHelp.addEventListener("click", () => elements.help.close());
window.addEventListener("popstate", () => {
  if (document.visibilityState === "hidden") {
    childContext.suspend();
    return;
  }
  if (childContext.resume()) {
    navigate(true, false);
    return;
  }
  stopPlayback();
  if (location.pathname === "/" || busy || recorder.running) {
    reset(true);
    return;
  }
  if (location.pathname === "/review" && session.screen === "show") session = revise(session);
  navigate(true);
});
window.addEventListener("pagehide", () => {
  childContext.suspend();
});
window.addEventListener("pageshow", () => {
  if (document.visibilityState !== "hidden") childContext.resume();
  navigate(true, false);
});
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "hidden") childContext.suspend();
  else {
    childContext.resume();
    navigate(true, false);
  }
});
watchOfflineInvalidation(invalidateRecording);
if (document.visibilityState !== "hidden") childContext.resume();
updateInputMode("idle");
navigate(true, false);
