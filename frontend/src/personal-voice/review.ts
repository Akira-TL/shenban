import {
  command,
  confirmSample,
  invalid,
  readBuild,
  readCapture,
  readDirectory,
  readDraft,
  removeSample,
  submitBuild,
  VoiceError,
} from "./api.ts";
import type { BuildPreview, Capture, Sample, VoiceJob } from "./contracts.ts";
import { originalPath, removeReuse } from "./reuse-api.ts";
import type { ReusedSample } from "./reuse-api.ts";
import { readCurrentReuses } from "./reuse.ts";
import { action, anchor, audioState, field, message, node, panel } from "./ui.ts";
import type { Page } from "./ui.ts";

const jobLabel: Record<VoiceJob["status"], string> = {
  queued: "等待执行",
  running: "正在生成声线",
  validating: "正在验证声线安全",
  cancel_requested: "已请求取消，等待执行结果",
  cancelled: "已取消",
  failed: "声线生成失败",
  succeeded: "已生成声线并完成安全验证",
};

const sampleLabel: Record<Sample["status"], string> = {
  quality_pending: "等待录音质量检查",
  quality_failed: "录音质量检查未能完成",
  accepted: "录音符合采集质量要求",
  rejected: "录音需要重新采集",
};

function restoreRemoval(before: HTMLElement, after: HTMLElement, active: Element | null): boolean {
  const removal = after.querySelector("details");
  const previous = before.querySelector("input");
  const reason = removal?.querySelector("input");
  if (!removal || !previous || !reason) return false;
  removal.open = true;
  reason.value = previous.value;
  if (!before.contains(active)) return true;
  if (active === previous) {
    reason.focus({ preventScroll: true });
    if (previous.selectionStart !== null)
      reason.setSelectionRange(
        previous.selectionStart,
        previous.selectionEnd ?? previous.selectionStart,
        previous.selectionDirection ?? undefined,
      );
  } else {
    const control = removal.querySelector<HTMLElement>(
      active instanceof HTMLButtonElement ? "button" : "summary",
    );
    control?.focus({ preventScroll: true });
  }
  return true;
}

export async function renderReview(page: Page): Promise<void> {
  const { workspace, signal } = page;
  const directory = await readDirectory(workspace, signal);
  const draft = directory.consentId ? await readDraft(workspace, signal) : undefined;
  if (!draft || (page.collectionId && page.collectionId !== draft.collectionId)) {
    const noDraft = panel("当前没有可查看的采集批次");
    noDraft.append(
      anchor("返回个人声线", page.link("intro")),
      anchor("选择预设声音", page.link("selection")),
    );
    page.data.append(noDraft);
    return;
  }
  const records = panel("录音与质量");
  const generation = panel("生成个人声线");
  page.data.append(
    records,
    audioState(page),
    generation,
    anchor("继续录制", page.link("capture", { collectionId: draft.collectionId }), true),
    anchor("选择播报声音", page.link("selection")),
  );
  let refreshTimer: ReturnType<typeof setTimeout> | undefined;
  let refreshRequest: AbortController | undefined;
  let output: Capture | null = null;
  let build: BuildPreview | null = null;
  let recordsState = "";
  let generationState = "";
  let editing = false;
  const keys = new Map<string, string>();
  const operation = (identity: string) => {
    const key = keys.get(identity) ?? crypto.randomUUID();
    keys.set(identity, key);
    return key;
  };
  page.onInterrupt(() => {
    clearTimeout(refreshTimer);
    refreshRequest?.abort();
  });
  document.addEventListener(
    "visibilitychange",
    () => {
      if (!document.hidden && !editing && page.data.contains(records)) refreshInBackground();
    },
    { signal },
  );

  function inspect(sample: Sample, capture: Capture, replacesReuse: boolean | null): HTMLElement {
    const section = node("article", undefined, "voice-sample");
    section.dataset.removalKey = `sample-${sample.sampleId}`;
    const word = capture.plan.items.find((item) => item.itemId === sample.itemId);
    const label = word?.text ?? "采集录音";
    section.append(
      node("h3", label),
      node("p", sample.confirmed ? "已确认采集样本" : sampleLabel[sample.status]),
    );
    if (sample.quality) {
      const ms = sample.quality.metrics.durationMs;
      section.append(
        node("p", `录音 ${(ms / 1000).toFixed(1)} 秒 · ${sample.quality.metrics.sampleRate} Hz`),
      );
      if (sample.quality.reasons.length) {
        const reasons = node("ul");
        for (const issue of sample.quality.reasons) reasons.append(node("li", issue));
        section.append(reasons);
      }
    }
    const row = node("div", undefined, "voice-actions");
    const playable = `/api/v1/recordings/${sample.recordingId}/media?purpose=voice_synthesis`;
    row.append(
      action("试听采集原音", () => page.audio.play(playable, "采集原音")),
      anchor(
        "重录这条",
        page.link("capture", {
          collectionId: capture.collection.collectionId,
          itemId: sample.itemId,
        }),
      ),
    );
    if (sample.status === "accepted" && !sample.confirmed && replacesReuse !== null) {
      const replaced = capture.samples.find(
        (item) => item.itemId === sample.itemId && item.confirmed,
      );
      row.append(
        action(
          replacesReuse ? "用新录音替换复用样本" : replaced ? "确认替换原样本" : "确认这条录音",
          (control) => {
            void mutate(async () => {
              const revision = capture.collection.revision;
              await confirmSample(
                workspace,
                sample,
                replaced,
                revision,
                operation(`confirm:${sample.sampleId}:${sample.revision}:${revision}`),
                signal,
              );
              signal.throwIfAborted();
              page.status.textContent = "采集样本已确认。";
            }, control);
          },
          true,
        ),
      );
    }
    section.append(row);
    const removal = node("details");
    removal.append(node("summary", "从批次移除样本"));
    const form = node("form", undefined, "voice-form");
    const reason = field(form, "移除原因", false, 2000);
    const submit = node("button", "确认移除", "voice-action");
    form.append(
      node("p", "移除后，这条录音不再计入当前采集的有效样本。原始音频依资料删除流程处理。"),
      submit,
    );
    removal.append(form);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      void mutate(async () => {
        const text = reason.value.trim().normalize("NFC");
        if (!text) return;
        await removeSample(
          workspace,
          sample,
          text,
          operation(`remove:${sample.sampleId}:${sample.revision}:${text}`),
          signal,
        );
        signal.throwIfAborted();
        page.status.textContent = "样本已从本次采集移除。";
      }, submit);
    });
    section.append(removal);
    return section;
  }

  function inspectReuse(sample: ReusedSample, capture: Capture): HTMLElement {
    const section = node("article", undefined, "voice-sample");
    section.dataset.removalKey = `reuse-${sample.reuseId}`;
    const item = capture.plan.items.find((entry) => entry.itemId === sample.itemId);
    const quality = sample.quality.metrics;
    section.append(
      node("h3", item?.text ?? "复用录音"),
      node("p", "已确认复用 · 通过声线采集质量检查"),
      node("p", `录音 ${(quality.durationMs / 1000).toFixed(1)} 秒 · ${quality.sampleRate} Hz`),
      action("试听识别原音", () => page.audio.play(originalPath(sample.recordingId), "识别原音")),
      anchor(
        "重新录制这条",
        page.link("capture", {
          collectionId: capture.collection.collectionId,
          itemId: sample.itemId,
        }),
      ),
    );
    const removal = node("details");
    removal.append(node("summary", "移除复用关联"));
    const form = node("form", undefined, "voice-form");
    const reason = field(form, "移除原因", false, 2000);
    const submit = node("button", "确认移除复用", "voice-action");
    form.append(node("p", "移除后，原识别录音及原采集记录仍保留。"), submit);
    removal.append(form);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      void mutate(async () => {
        const text = reason.value.trim().normalize("NFC");
        if (!text) return;
        await removeReuse(
          workspace,
          capture.collection,
          sample.reuseId,
          text,
          operation(`reuse-remove:${sample.reuseId}:${capture.collection.revision}:${text}`),
          signal,
        );
        signal.throwIfAborted();
        page.status.textContent = "已移除这条复用关联。";
      }, submit);
    });
    section.append(removal);
    return section;
  }

  function show(
    capture: Capture,
    summary: BuildPreview | null,
    warning: string | null,
    reused: readonly ReusedSample[],
    reuseWarning: string | null,
  ): void {
    const states = capture.samples.map(
      (sample) => `${sample.sampleId}:${sample.revision}:${sample.confirmed}`,
    );
    const sampleMarker = JSON.stringify([
      capture.collection.revision,
      states,
      reused.map((entry) => entry.reuseId),
      reuseWarning,
    ]);
    if (sampleMarker !== recordsState) {
      recordsState = sampleMarker;
      const active = document.activeElement;
      const previous = Array.from(records.querySelectorAll<HTMLElement>("[data-removal-key]"));
      const openRemovals = previous.filter((row) => row.querySelector("details[open]"));
      const reuseItems = new Set(reused.map((entry) => entry.itemId));
      const confirmed = new Set([...capture.collection.confirmedItemIds, ...reuseItems]).size;
      const samples = [...capture.samples].sort(
        (first, second) =>
          Number(second.sampleId === page.sampleId) - Number(first.sampleId === page.sampleId),
      );
      const rows = [
        ...samples.map((sample) =>
          inspect(sample, capture, reuseWarning === null ? reuseItems.has(sample.itemId) : null),
        ),
        ...reused.map((sample) => inspectReuse(sample, capture)),
      ];
      const visible = new Set(rows.map((row) => row.dataset.removalKey));
      if (previous.some((row) => !visible.has(row.dataset.removalKey))) page.audio.stop();
      const heading = node("h2", "录音与质量");
      heading.tabIndex = -1;
      records.replaceChildren(
        heading,
        node("p", `${reuseWarning === null ? "已确认" : "已确认新录音"} ${confirmed} 条。`),
      );
      if (reuseWarning !== null)
        records.append(
          node("p", `复用记录暂无法核对。${reuseWarning}`),
          action("重新核对复用记录", () => refreshInBackground()),
        );
      if (!rows.length && reuseWarning === null) records.append(node("p", "当前尚无已提交录音。"));
      records.append(...rows);
      for (const before of openRemovals) {
        const replacement = rows.find(
          (row) => row.dataset.removalKey === before.dataset.removalKey,
        );
        const restored = replacement && restoreRemoval(before, replacement, active);
        if (!restored && before.contains(active)) heading.focus({ preventScroll: true });
      }
    }
    const summaryMarker = JSON.stringify([summary, warning]);
    if (summaryMarker === generationState) return;
    generationState = summaryMarker;
    generation.replaceChildren(node("h2", "生成个人声线"));
    if (warning) generation.append(node("p", warning));
    if (!summary) return;
    const latest = summary.latestJob;
    if (latest) {
      const status = node("p", jobLabel[latest.status], "voice-job-state");
      status.setAttribute("role", "status");
      generation.append(status);
      if (latest.readyEvent) {
        generation.append(
          node("p", `声线版本 第 ${latest.readyEvent.version} 版`),
          node("p", `安全验证事件编号 ${latest.readyEvent.eventId}`),
        );
      }
      if (latest.errorCode === "VOICE_SERVICE_STATUS_UNKNOWN")
        generation.append(node("p", "当前无法核对执行状态，请稍后刷新。"));
      else if (latest.status === "failed")
        generation.append(node("p", "可以保留已确认样本并重试生成。"));
      else if (latest.errorCode === "VOICE_SAFETY_UNVERIFIED")
        generation.append(node("p", "这次未取得与样本和本人对应的安全验证回执。"));
      else if (latest.errorCode === "VOICE_INPUT_UNAVAILABLE")
        generation.append(node("p", "任务关联的样本、授权或批准条件已变化。"));
      if (latest.progress !== null) {
        const progress = node("progress");
        progress.max = 100;
        progress.value = latest.progress;
        progress.setAttribute("aria-label", "服务返回的声线生成进度");
        generation.append(progress);
      }
      if (latest.status === "succeeded")
        generation.append(anchor("查看声线与启用状态", page.link("selection"), true));
      else if (latest.status === "failed" && summary.available)
        generation.append(commandButton(capture, latest, "retry"));
      else if (["queued", "running", "validating"].includes(latest.status))
        generation.append(commandButton(capture, latest, "cancel"));
    } else {
      generation.append(node("p", "提交后可离开本页，稍后返回查看实际任务状态。"));
    }
    if (summary.reason) generation.append(node("p", summary.reason));
    if (summary.sampleCount !== null && summary.minimumSamples !== null)
      generation.append(
        node(
          "p",
          `可用于生成的确认样本 ${summary.sampleCount} 条，获准最低数量 ${summary.minimumSamples} 条。`,
        ),
      );
    if (summary.available && latest?.status !== "failed") {
      generation.append(
        action(
          "提交生成",
          (control) => {
            void mutate(async () => {
              const job = await submitBuild(
                workspace,
                capture,
                summary,
                operation(`build:${summary.collectionRevision}`),
                signal,
              );
              signal.throwIfAborted();
              page.status.textContent = `已登记任务，${jobLabel[job.status]}。`;
            }, control);
          },
          true,
        ),
      );
    }
  }

  function commandButton(capture: Capture, job: VoiceJob, requested: "cancel" | "retry") {
    return action(requested === "retry" ? "重试生成" : "请求取消", (control) => {
      void mutate(async () => {
        const result = await command(
          workspace,
          capture,
          job,
          requested,
          operation(`${requested}:${job.jobId}:${job.revision}`),
          signal,
        );
        signal.throwIfAborted();
        page.status.textContent = `${jobLabel[result.status]}。`;
      }, control);
    });
  }

  async function refresh(repeating: boolean): Promise<void> {
    if (signal.aborted || document.hidden || editing || !draft) return;
    refreshRequest?.abort();
    const request = new AbortController();
    refreshRequest = request;
    const readSignal = AbortSignal.any([signal, request.signal]);
    const capture = await readCapture(workspace, draft.collectionId, readSignal).catch(
      (error: unknown) => {
        if (!readSignal.aborted) throw error;
        return null;
      },
    );
    if (!capture || readSignal.aborted) return;
    if (
      capture.collection.collectionPlanVersionId !== draft.collectionPlanVersionId ||
      capture.collection.consentId !== draft.consentId
    )
      throw invalid();
    let summary: BuildPreview | null = null;
    let warning: string | null = null;
    let reused: readonly ReusedSample[] = [];
    let reuseWarning: string | null = null;
    try {
      reused = await readCurrentReuses(workspace, capture.collection, readSignal);
    } catch (error) {
      if (readSignal.aborted) return;
      reuseWarning = message(error);
    }
    try {
      const result = await readBuild(workspace, capture, readSignal);
      if (result.collectionRevision === capture.collection.revision) summary = result;
      else warning = "采集批次已变化，请重新核对录音及生成条件。";
    } catch (error) {
      warning = message(error);
    }
    if (editing || readSignal.aborted || document.hidden) return;
    output = capture;
    build = summary;
    show(capture, summary, warning, reused, reuseWarning);
    if (repeating) schedule();
  }

  function refreshInBackground(): void {
    clearTimeout(refreshTimer);
    void refresh(true).catch((error: unknown) => {
      if (signal.aborted) return;
      page.audio.stop();
      page.status.textContent = message(error);
      page.data.replaceChildren(
        anchor("重新核对当前录音", page.link("review", { collectionId: draft!.collectionId })),
      );
    });
  }

  function schedule(): void {
    clearTimeout(refreshTimer);
    if (signal.aborted || document.hidden || editing) return;
    const pending = output?.samples.some((sample) => sample.status === "quality_pending");
    const latest = build?.latestJob;
    if (
      !pending &&
      !latest?.readyEvent &&
      !["queued", "running", "validating", "cancel_requested"].some(
        (item) => item === latest?.status,
      )
    )
      return;
    refreshTimer = setTimeout(refreshInBackground, 3_000);
  }

  async function mutate(write: () => Promise<void>, control: HTMLButtonElement): Promise<void> {
    if (editing || signal.aborted) return;
    editing = true;
    clearTimeout(refreshTimer);
    refreshRequest?.abort();
    page.audio.stop();
    await page.run(async () => {
      try {
        await write();
      } catch (error) {
        if (error instanceof VoiceError && error.status === 409) {
          editing = false;
          await refresh(false).catch(() => {});
        }
        throw error;
      }
      editing = false;
      await refresh(false);
    }, control);
    editing = false;
    schedule();
  }

  await refresh(true);
}
