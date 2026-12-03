import { AudioCapture } from "../audio/capture.ts";
import {
  createDraft,
  discardDraft,
  invalid,
  readCapture,
  readDirectory,
  readDraft,
  readPlans,
} from "./api.ts";
import type { Capture } from "./contracts.ts";
import { readCurrentReuses } from "./reuse.ts";
import { action, anchor, audioState, message, node, panel } from "./ui.ts";
import type { Page } from "./ui.ts";
import { durationLimit, SampleUpload, uploadContext } from "./upload.ts";
import type { UploadContext } from "./upload.ts";

function captureUnavailable(page: Page, reason: string, collectionId?: string): void {
  const notice = panel("暂时无法录制");
  notice.append(node("p", reason), anchor("返回个人声线", page.link("intro")));
  if (collectionId) notice.append(anchor("查看已提交录音", page.link("review", { collectionId })));
  page.data.append(notice);
}

export async function renderCapture(page: Page): Promise<void> {
  const { workspace, signal } = page;
  const directory = await readDirectory(workspace, signal);
  const draft = directory.consentId ? await readDraft(workspace, signal) : undefined;
  if (page.collectionId && page.collectionId !== draft?.collectionId) {
    captureUnavailable(page, "这份采集批次已变化，请重新打开当前儿童的草稿。", draft?.collectionId);
    return;
  }
  if (
    !directory.collectionAvailable ||
    !directory.collectionPlanVersionId ||
    !directory.consentId
  ) {
    captureUnavailable(
      page,
      directory.collectionUnavailableReason ?? "当前缺少获准采集计划。",
      draft?.collectionId,
    );
    return;
  }
  if (!draft) {
    const planId = directory.collectionPlanVersionId;
    const consent = directory.consentId;
    const plans = await readPlans(workspace, signal);
    const authorized = plans.plans.find((plan) => plan.collectionPlanVersionId === planId);
    if (
      !authorized ||
      plans.consentId !== consent ||
      authorized.dataOrigin !== workspace.dataOrigin
    ) {
      captureUnavailable(page, "获准声线服务对应的采集计划暂不可读取。");
      return;
    }
    const info = panel(authorized.title);
    info.append(
      node("p", `采集计划版本 ${authorized.version}`),
      node("p", `含 ${authorized.items.length} 条跟读材料。`),
      node("p", authorized.deviceNotes),
    );
    const key = crypto.randomUUID();
    info.append(
      action(
        "建立采集批次",
        (control) => {
          void page.run(async () => {
            const saved = await createDraft(workspace, planId, consent, key, signal);
            signal.throwIfAborted();
            location.replace(page.link("capture", { collectionId: saved.collectionId }));
          }, control);
        },
        true,
      ),
    );
    page.data.append(info);
    return;
  }
  if (draft.collectionPlanVersionId !== directory.collectionPlanVersionId) {
    const notice = panel("采集计划已更新");
    notice.append(
      node("p", "已有草稿按上一计划采集。你可以查看已提交的录音，或确认清除旧草稿后使用新计划。"),
      anchor("查看旧草稿", page.link("review", { collectionId: draft.collectionId })),
    );
    const discard = node("details");
    discard.append(node("summary", "清除此采集草稿"));
    discard.append(
      action("确认清除", (control) => {
        void page.run(async () => {
          await discardDraft(workspace, draft, signal);
          signal.throwIfAborted();
          location.replace(page.link("capture"));
        }, control);
      }),
    );
    notice.append(discard);
    page.data.append(notice);
    return;
  }
  const capture = await readCapture(workspace, draft.collectionId, signal);
  if (
    capture.collection.collectionPlanVersionId !== draft.collectionPlanVersionId ||
    capture.collection.consentId !== draft.consentId
  )
    throw invalid();
  if (!capture.recordingAvailable) {
    captureUnavailable(
      page,
      capture.unavailableReason ?? "录音权限或质量规则暂不可用。",
      draft.collectionId,
    );
    return;
  }
  const context = await uploadContext(workspace, capture.collection, signal);
  const reusedItems = await readCurrentReuses(workspace, capture.collection, signal)
    .then((samples) => samples.map((sample) => sample.itemId))
    .catch(() => null);
  if (signal.aborted) return;
  renderRecorder(page, capture, context, reusedItems);
}

function renderRecorder(
  page: Page,
  capture: Capture,
  context: UploadContext,
  reusedItems: readonly string[] | null,
): void {
  const { collection, plan } = capture;
  const reused = new Set(reusedItems ?? []);
  const confirmed = new Set([...collection.confirmedItemIds, ...reused]);
  const candidate =
    plan.items.find((choice) => choice.itemId === page.itemId) ??
    plan.items.find((choice) => !confirmed.has(choice.itemId)) ??
    plan.items[0];
  if (!candidate) {
    captureUnavailable(page, "当前采集计划没有可录制的词条。", collection.collectionId);
    return;
  }
  const item = candidate;
  const ids = { collectionId: collection.collectionId, itemId: item.itemId };
  const microphone = new AudioCapture();
  let upload: SampleUpload | null = null;
  let localClip: string | null = null;
  let phase: "idle" | "starting" | "recording" | "encoding" | "review" = "idle";
  let fetching = false;
  let hold: ReturnType<typeof setTimeout> | undefined;
  let pressed = false;
  let ignoreClick = false;
  let timeMs = 0;
  const navigator = panel();
  navigator.append(
    node(
      "p",
      `${reusedItems === null ? "已确认新录音" : "已确认"} ${confirmed.size} / ${plan.items.length} 条`,
      "voice-count",
    ),
  );
  if (reusedItems === null) navigator.append(node("p", "复用进度暂无法核对，可以继续独立录制。"));
  const bar = node("progress");
  bar.max = plan.items.length;
  bar.value = confirmed.size;
  bar.setAttribute("aria-label", "已确认词条");
  const grid = node("div", undefined, "voice-items");
  for (const word of plan.items) {
    const destination = page.link("capture", { ...ids, itemId: word.itemId });
    const target = anchor(word.text, destination);
    if (word.itemId === item.itemId) target.setAttribute("aria-current", "page");
    if (confirmed.has(word.itemId))
      target.append(node("small", reused.has(word.itemId) ? "已复用" : "已确认"));
    grid.append(target);
  }
  navigator.append(bar, grid);

  const prompt = panel();
  const position = plan.items.findIndex((choice) => choice.itemId === item.itemId) + 1;
  const caption = node("p", `第 ${position} 条 · ${plan.title}`, "voice-kicker");
  const text = node("h2", item.text, "voice-word");
  const demoPath = `/api/v1/contents/${item.contentVersionId}/assets/${item.audioAssetId}`;
  const demo = action("听标准发音", () => {
    if (phase === "idle" && !fetching) page.audio.play(demoPath, "示范音频");
  });
  prompt.append(caption, text, demo);

  const controls = panel();
  controls.classList.add("voice-recorder");
  const level = node("meter");
  level.max = 1;
  level.min = 0;
  level.value = 0;
  level.setAttribute("aria-label", "麦克风音量");
  const duration = node("output", "00:00", "voice-timer");
  duration.setAttribute("aria-label", "实际录音时长");
  const record = action(
    "开始录音",
    () => {
      if (ignoreClick) {
        ignoreClick = false;
        return;
      }
      if (phase === "idle") void start();
      else if (phase === "recording") void finish();
    },
    true,
  );
  record.classList.add("voice-record-button");
  const help = node("p", "点按开始，再点按结束。也可按住录音，松开后检查。");
  const reviewActions = node("div", undefined, "voice-actions");
  const local = action("试听本段录音", () => {
    if (localClip) page.audio.play(localClip, "本段原始录音");
  });
  const send = action(
    "提交并检查质量",
    (control) => {
      const current = upload;
      if (!current || fetching) return;
      fetching = true;
      update();
      page.audio.stop();
      void page
        .run(async () => {
          const received = await current.publish(page.workspace, collection, context, page.signal);
          if (page.signal.aborted || upload !== current) return;
          releaseClip();
          phase = "idle";
          location.assign(page.link("review", { ...ids, sampleId: received.sampleId }));
        }, control)
        .finally(() => {
          fetching = false;
          if (page.signal.aborted) return;
          if (page.status.textContent) send.textContent = "继续核对这次提交";
          update();
        });
    },
    true,
  );
  const cancel = action("取消本段", () => void discard());
  const redo = action("重新录制", () => void discard());
  reviewActions.append(local, send, redo);
  controls.append(level, duration, record, help, cancel, reviewActions, audioState(page));
  page.data.append(
    navigator,
    prompt,
    controls,
    anchor("查看录音及生成状态", page.link("review", ids)),
  );

  function update() {
    record.disabled = fetching || phase === "encoding";
    record.textContent =
      phase === "recording" ? "结束录音" : phase === "starting" ? "正在开启麦克风" : "开始录音";
    record.setAttribute("aria-pressed", String(phase === "recording"));
    record.hidden = phase === "review";
    controls.dataset.recording = String(phase === "recording");
    demo.disabled = phase !== "idle" || fetching;
    reviewActions.hidden = phase !== "review";
    cancel.hidden = phase !== "starting" && phase !== "recording" && phase !== "encoding";
    local.disabled = fetching;
    redo.disabled = fetching;
    send.disabled = fetching;
    const wholeSeconds = Math.floor(timeMs / 1000);
    const minutes = String(Math.floor(wholeSeconds / 60)).padStart(2, "0");
    duration.textContent = `${minutes}:${String(wholeSeconds % 60).padStart(2, "0")}`;
  }

  function releaseClip(): void {
    page.audio.stop();
    if (localClip) URL.revokeObjectURL(localClip);
    localClip = null;
    upload = null;
  }

  async function discard(): Promise<void> {
    const previous = upload;
    microphone.cancel();
    releaseClip();
    phase = "idle";
    timeMs = 0;
    level.value = 0;
    update();
    if (previous) await page.run(() => previous.discard(page.workspace, page.signal));
  }

  async function start(): Promise<void> {
    if (phase !== "idle" || page.signal.aborted) return;
    page.status.textContent = "";
    page.audio.stop();
    phase = "starting";
    timeMs = 0;
    update();
    try {
      const ready = await microphone.start({
        maximumMs: durationLimit(context),
        preserveLevels: true,
        frame: (frame) => {
          timeMs = frame.durationMs;
          level.value = frame.amplitude;
          update();
        },
        limit: () => {
          if (phase === "recording") void finish();
        },
        interrupted: (reason) => {
          void discard();
          page.status.textContent = reason;
        },
      });
      if (ready && phase === "starting") {
        phase = "recording";
        update();
      }
    } catch (error) {
      void discard();
      page.status.textContent = message(error);
    }
  }

  async function finish(): Promise<void> {
    if (phase !== "recording") return;
    phase = "encoding";
    update();
    try {
      const wav = await microphone.finish();
      if (page.signal.aborted || phase !== "encoding") return;
      localClip = URL.createObjectURL(wav);
      upload = new SampleUpload(item.itemId, wav);
      phase = "review";
      update();
    } catch (error) {
      if (phase === "encoding") {
        void discard();
        page.status.textContent = message(error);
      }
    }
  }

  record.addEventListener("pointerdown", (event) => {
    if (event.button !== 0 || phase !== "idle") return;
    pressed = false;
    record.setPointerCapture(event.pointerId);
    hold = setTimeout(() => {
      pressed = true;
      void start();
    }, 220);
  });
  record.addEventListener("pointerup", () => {
    clearTimeout(hold);
    if (!pressed) return;
    pressed = false;
    ignoreClick = true;
    setTimeout(() => {
      ignoreClick = false;
    }, 0);
    if (phase === "starting") void discard();
    else void finish();
  });
  record.addEventListener("pointercancel", () => {
    clearTimeout(hold);
    pressed = false;
    if (phase === "recording" || phase === "starting") void discard();
  });
  page.onInterrupt(() => {
    clearTimeout(hold);
    pressed = false;
    if (!fetching && phase !== "idle") {
      void discard();
      page.status.textContent = "录音或试听已停止，未提交片段已丢弃。";
    }
  });
  window.addEventListener(
    "beforeunload",
    (event) => {
      if (phase !== "idle" && !fetching) event.preventDefault();
    },
    { signal: page.signal },
  );
  update();
}
