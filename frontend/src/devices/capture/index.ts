import { sameId } from "../../grants/api/primitives.ts";
import type { RecordingJob } from "../../recording-upload/contracts.ts";
import { message } from "../api.ts";
import { CaptureApi, captureLabels, type Capture, type CaptureScope } from "./api.ts";
import { CapturedUpload } from "./upload.ts";

interface Options {
  readonly beforeStart?: () => void | Promise<void>;
  readonly onRecordingReady?: (recordingId: string) => void;
}

const terminal = new Set(["stopped", "rejected", "cancelled"]);

function button(label: string, invoke: () => void): HTMLButtonElement {
  const element = document.createElement("button");
  element.type = "button";
  element.textContent = label;
  element.className = "plan-button";
  element.addEventListener("click", invoke);
  return element;
}

export function mountDeviceCapture(
  root: HTMLElement,
  scope: CaptureScope,
  options: Options = {},
): void {
  if (scope.signal.aborted) return;
  const api = new CaptureApi(scope);
  const panel = document.createElement("section");
  panel.className = "plan-card";
  const title = document.createElement("h2");
  title.textContent = "外设录音";
  const status = document.createElement("p");
  status.setAttribute("role", "status");
  const details = document.createElement("p");
  const check = button("核对外设采音能力", () => void prepare());
  const begin = button("开始外设录音", () => void start());
  const end = button("请求停录", () => void stop(false));
  const discard = button("取消并丢弃", () => void stop(true));
  const query = button("核对设备回执", () => void refresh());
  const submit = button("提交本段录音", () => void submitAudio());
  panel.append(title, status, details, check, begin, end, discard, query, submit);
  root.append(panel);

  let capability: Awaited<ReturnType<CaptureApi["capability"]>>["data"] | null = null;
  let capture: Capture | null = null;
  let transport: AbortController | null = null;
  let upload: CapturedUpload | null = null;
  let job: RecordingJob | null = null;
  let busy = false;
  let stopping = false;
  let reading = false;
  let readOnlyDiscard = false;
  let leaveRequested = false;

  function draw(text = ""): void {
    if (scope.signal.aborted) return;
    const state = capture?.state;
    const active = !!state && !terminal.has(state);
    const clip = !!capture?.audio && !capture.discarded && !readOnlyDiscard;
    const discardPending = !!capture && readOnlyDiscard && !capture.discarded;
    status.textContent =
      text ||
      (discardPending
        ? "本次录音不会提交。请核对停录和丢弃请求。"
        : state
          ? captureLabels[state]
          : capability
            ? "当前外设可采音。"
            : "请先核对所选外设。");
    details.textContent = capture?.receiptId
      ? `设备回执 ${capture.receiptId}${
          capture.observedAt
            ? ` · ${new Intl.DateTimeFormat("zh-CN", {
                dateStyle: "short",
                timeStyle: "medium",
              }).format(new Date(capture.observedAt))}`
            : ""
        }`
      : capability
        ? `本次采音最长 ${capability.maxCaptureMs / 1000} 秒。`
        : "";
    check.disabled = busy || stopping || active || discardPending || (clip && !job);
    begin.hidden = !capability;
    begin.disabled = check.disabled || !capability || capture !== null;
    end.hidden = !active;
    end.disabled = stopping;
    discard.hidden = !active && !discardPending && !(clip && !job);
    discard.disabled = stopping || (!active && busy);
    query.hidden = !capture;
    query.disabled = reading || stopping;
    submit.hidden = !clip && !job;
    submit.disabled =
      busy ||
      stopping ||
      readOnlyDiscard ||
      job?.status === "succeeded" ||
      job?.status === "failed" ||
      job?.status === "cancelled";
    submit.textContent = job ? "读取录音处理结果" : "提交本段录音";
  }

  function accept(value: Capture): void {
    if (scope.signal.aborted) return;
    if (
      capture &&
      (!sameId(capture.captureId, value.captureId) || capture.revision > value.revision)
    )
      return;
    capture = value;
    if (value.discarded) {
      readOnlyDiscard = true;
      upload = null;
      if (terminal.has(value.state)) leaveRequested = false;
    }
  }

  async function prepare(): Promise<void> {
    if (busy || stopping || scope.signal.aborted) return;
    busy = true;
    capability = null;
    draw("正在核对设备、协议与采音授权…");
    try {
      const prior = await api.current(scope.signal);
      if (prior) {
        capture = prior.data;
        draw("此绑定仍有待核对的录音，可以读取回执或请求停录。");
        return;
      }
      capture = null;
      upload = job = null;
      readOnlyDiscard = leaveRequested = false;
      const result = await api.capability(scope.signal);
      capability = result.data;
      draw();
    } catch (error: unknown) {
      draw(message(error, "设备采音能力暂无法核对。"));
    } finally {
      busy = false;
      draw(status.textContent);
    }
  }

  async function start(): Promise<void> {
    if (busy || stopping || scope.signal.aborted || !capability || capture) return;
    const selected = capability;
    const control = new AbortController();
    transport = control;
    const signal = AbortSignal.any([scope.signal, control.signal]);
    busy = true;
    draw("正在准备外设录音…");
    try {
      await options.beforeStart?.();
      signal.throwIfAborted();
      const { data: reserved } = await api.reserve(selected, crypto.randomUUID(), signal);
      capture = reserved;
      signal.throwIfAborted();
      draw("正在请求设备开始采音…");
      const { data } = await api.start(reserved, signal);
      accept(data);
      draw();
    } catch (error: unknown) {
      if (!signal.aborted) {
        if (capture?.state === "reserved")
          capture = { ...capture, state: "unknown", connection: "unknown" };
        draw(message(error, "开始结果待核对，可读取设备状态或请求停录。"));
      }
    } finally {
      if (transport === control) transport = null;
      busy = false;
      draw(status.textContent);
    }
  }

  async function refresh(): Promise<void> {
    if (reading || stopping || scope.signal.aborted || !capture) return;
    const current = capture;
    reading = true;
    draw("正在核对原录音的设备回执…");
    try {
      accept((await api.status(current, scope.signal)).data);
      draw();
    } catch (error: unknown) {
      draw(message(error, "当前设备状态待核对。"));
    } finally {
      reading = false;
      draw(status.textContent);
    }
  }

  async function stop(drop: boolean): Promise<void> {
    if (!capture || stopping || scope.signal.aborted) return;
    const current = capture;
    const dropping = drop || readOnlyDiscard;
    stopping = true;
    if (dropping) {
      readOnlyDiscard = true;
      transport?.abort();
      upload = null;
    }
    draw(dropping ? "正在请求丢弃，并核对设备停录回执…" : "正在请求设备停录，等待物理回执…");
    try {
      accept((await api.stop(current, dropping, scope.signal)).data);
      draw();
    } catch (error: unknown) {
      if (capture && !terminal.has(capture.state))
        capture = { ...capture, state: "unknown", connection: "unknown" };
      draw(message(error, "停录结果待核对，可按原指令再次请求停录。"));
    } finally {
      stopping = false;
      draw(status.textContent);
    }
  }

  async function submitAudio(): Promise<void> {
    if (
      busy ||
      stopping ||
      scope.signal.aborted ||
      readOnlyDiscard ||
      !capture ||
      (!capture.audio && !upload)
    )
      return;
    const controller = new AbortController();
    transport = controller;
    const signal = AbortSignal.any([scope.signal, controller.signal]);
    const task = upload ?? (upload = new CapturedUpload(api, capture));
    busy = true;
    draw("正在核对外设录音与处理回执…");
    try {
      const result = await task.read(signal);
      signal.throwIfAborted();
      job = result;
      if (result.status === "succeeded" && result.resultRef) {
        draw("外设录音已通过实际处理。");
        options.onRecordingReady?.(result.resultRef);
      } else if (result.status === "failed" || result.status === "cancelled") {
        draw(result.errorCode ? `录音处理失败（${result.errorCode}）。` : "本次录音处理已结束。");
      } else {
        draw("录音已提交处理，等待结果。");
      }
    } catch (error: unknown) {
      if (!signal.aborted) draw(message(error, "录音提交结果待核对，可继续查询原请求。"));
    } finally {
      if (transport === controller) transport = null;
      busy = false;
      draw(status.textContent);
    }
  }

  function interrupt(): void {
    transport?.abort();
    if (
      capture &&
      !leaveRequested &&
      (!terminal.has(capture.state) || (capture.audio && !job && !upload))
    ) {
      leaveRequested = true;
      readOnlyDiscard = true;
      api.discardOnLeave(capture);
      draw("已尝试发送丢弃和停录请求，物理状态待重新核对。");
    }
  }

  function resumeInterruption(): void {
    if (leaveRequested) void stop(true);
  }

  const listeners = new AbortController();
  function onVisibility(): void {
    if (document.hidden) interrupt();
    else resumeInterruption();
  }
  document.addEventListener("visibilitychange", onVisibility, { signal: listeners.signal });
  window.addEventListener("pagehide", interrupt, { signal: listeners.signal });
  window.addEventListener("offline", interrupt, { signal: listeners.signal });
  window.addEventListener("online", resumeInterruption, { signal: listeners.signal });
  scope.signal.addEventListener(
    "abort",
    () => {
      interrupt();
      listeners.abort();
      panel.remove();
    },
    { once: true },
  );
  draw();
}
