import "@fontsource-variable/noto-sans-sc";
import "@phosphor-icons/web/duotone/style.css";
import "./styles.css";
import { exampleRecording, recognizeWav } from "./api.ts";
import { AudioCapture } from "./audio/capture.ts";
import { StandardSpeech } from "./audio/speech.ts";
import { normalizeAudio } from "./audio/wav.ts";
import { beginDraft, confirmDraft, revise } from "./state.ts";
import type { InputSource, Session } from "./state.ts";
import { elements, notify, setRecordMode, showBusy, showSession, showSpeaking } from "./view.ts";

let session: Session = { screen: "speak" };
let audioUrl: string | null = null;
let timer: number | undefined;
let operation = 0;
let request: AbortController | null = null;
let busy = false;
let speaking = false;
const recorder = new AudioCapture();
const speech = new StandardSpeech();

function navigate(replace = false, focus = true): void {
  const path = session.screen === "speak" ? "/" : `/${session.screen}`;
  if (location.pathname !== path) {
    if (replace) history.replaceState(null, "", path);
    else history.pushState(null, "", path);
  }
  showSession(session, audioUrl !== null, focus);
  if (focus) window.scrollTo({ top: 0, behavior: "instant" });
}

function stopTimer(): void {
  if (timer !== undefined) window.clearInterval(timer);
  timer = undefined;
}

function stopPlayback(): void {
  speech.stop();
  elements.audio.pause();
  speaking = false;
  showSpeaking(false);
}

function clearAudio(): void {
  elements.audio.removeAttribute("src");
  if (audioUrl) URL.revokeObjectURL(audioUrl);
  audioUrl = null;
}

function clearSession(): void {
  operation += 1;
  request?.abort();
  request = null;
  recorder.cancel();
  stopTimer();
  stopPlayback();
  clearAudio();
  busy = false;
  session = { screen: "speak" };
  if (elements.help.open) elements.help.close();
  notify();
  showBusy(false);
  setRecordMode("idle");
}

function reset(replace = false): void {
  clearSession();
  navigate(replace);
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
  const current = ++operation;
  request?.abort();
  const controller = new AbortController();
  request = controller;
  stopTimer();
  stopPlayback();
  busy = true;
  notify();
  setRecordMode("busy");
  showBusy(true, "正在准备录音，请稍候…");
  try {
    const wav = await normalizeAudio(await load(controller.signal));
    if (current !== operation) return;
    showBusy(true);
    const result = await recognizeWav(wav, controller.signal);
    if (current !== operation) return;
    clearAudio();
    audioUrl = URL.createObjectURL(wav);
    elements.audio.src = audioUrl;
    session = beginDraft(result.text, source);
    navigate();
  } catch (error) {
    if (current === operation && !controller.signal.aborted) explain(error);
  } finally {
    if (current === operation) {
      request = null;
      busy = false;
      showBusy(false);
      setRecordMode("idle");
    }
  }
}

async function toggleRecording(): Promise<void> {
  if (busy) return;
  if (recorder.running) {
    await recognize(() => recorder.finish(), "recognition");
    return;
  }
  const current = ++operation;
  busy = true;
  notify();
  setRecordMode("busy");
  showBusy(true, "正在打开麦克风…");
  try {
    if (!(await recorder.start()) || current !== operation) return;
    busy = false;
    showBusy(false);
    setRecordMode("recording");
    const started = Date.now();
    timer = window.setInterval(() => {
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
    setRecordMode("idle");
  }
}

elements.record.addEventListener("click", () => void toggleRecording());
elements.orb.addEventListener("click", () => elements.record.click());
elements.upload.addEventListener("click", () => elements.file.click());
elements.file.addEventListener("change", () => {
  const file = elements.file.files?.[0];
  elements.file.value = "";
  if (!file) return;
  if (file.size > 20_000_000) {
    notify("请选择一段30秒以内的短录音，或直接打字表达");
    return;
  }
  void recognize(() => Promise.resolve(file), "recognition");
});
elements.example.addEventListener("click", () => void recognize(exampleRecording, "example"));
elements.cancel.addEventListener("click", () => reset());
elements.type.addEventListener("click", () => {
  session = beginDraft("", "typed");
  notify();
  navigate();
  elements.draft.focus();
});
document.querySelectorAll<HTMLButtonElement>("[data-phrase]").forEach((button) => {
  button.addEventListener("click", () => {
    session = beginDraft(button.dataset.phrase ?? "", "phrase");
    notify();
    navigate();
  });
});
elements.draft.addEventListener("input", () => {
  elements.confirm.disabled = !elements.draft.value.trim();
});
elements.confirm.addEventListener("click", () => {
  if (session.screen !== "review") return;
  try {
    session = confirmDraft(beginDraft(elements.draft.value, session.source));
    notify();
    stopPlayback();
    navigate();
  } catch (error) {
    explain(error);
  }
});
elements.listen.addEventListener("click", () => {
  if (!audioUrl) return;
  const currentAudio = audioUrl;
  elements.audio.currentTime = 0;
  void elements.audio.play().catch(() => {
    if (session.screen === "review" && currentAudio === audioUrl) {
      notify("录音暂时无法回放，可以核对文字或重新录制");
    }
  });
});
elements.edit.addEventListener("click", () => {
  if (session.screen !== "show") return;
  stopPlayback();
  session = revise(session);
  notify();
  navigate();
});
elements.speak.addEventListener("click", async () => {
  if (session.screen !== "show") return;
  if (speaking) {
    stopPlayback();
    return;
  }
  speaking = true;
  showSpeaking(true);
  notify();
  const ended = (): void => {
    speaking = false;
    showSpeaking(false);
  };
  try {
    await speech.play(session.text, ended, (message) => {
      ended();
      notify(message);
    });
  } catch (error) {
    ended();
    explain(error);
  }
});
for (const button of [elements.retry, elements.next])
  button.addEventListener("click", () => reset());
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
  stopPlayback();
  if (location.pathname === "/") {
    reset(true);
    return;
  }
  if (location.pathname === "/review" && session.screen === "show") session = revise(session);
  navigate(true);
});
window.addEventListener("pagehide", () => {
  clearSession();
  showSession(session, false, false);
});
window.addEventListener("pageshow", () => navigate(true, false));
setRecordMode("idle");
navigate(true, false);
