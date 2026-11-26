export interface Recognition {
  readonly text: string;
  readonly modelVersion: string;
  readonly latencyMs: number;
}

function parseRecognition(value: unknown): Recognition {
  if (typeof value !== "object" || value === null) throw new Error("识别结果暂时无法读取，请重试");
  if ("decision" in value && value.decision === "unavailable") {
    const reason =
      "failure_reason" in value && typeof value.failure_reason === "string"
        ? value.failure_reason
        : "这次没有识别出可核对的文字，请重试或直接打字";
    throw new Error(reason);
  }
  if (
    !("decision" in value) ||
    value.decision !== "needs_confirmation" ||
    !("transcript_candidates" in value) ||
    !Array.isArray(value.transcript_candidates) ||
    !("model_version" in value) ||
    typeof value.model_version !== "string" ||
    !("latency_ms" in value) ||
    typeof value.latency_ms !== "number"
  ) {
    throw new Error("识别结果暂时无法读取，请重试");
  }
  const first: unknown = value.transcript_candidates[0];
  if (
    typeof first !== "object" ||
    first === null ||
    !("text" in first) ||
    typeof first.text !== "string" ||
    !first.text.trim()
  ) {
    throw new Error("这次没有识别出文字，可以重新录制或直接打字");
  }
  return { text: first.text, modelVersion: value.model_version, latencyMs: value.latency_ms };
}

export async function recognizeWav(audio: Blob, signal: AbortSignal): Promise<Recognition> {
  const form = new FormData();
  form.append("audio", audio, "recording.wav");
  form.append("model", "adapted");
  let response: Response;
  try {
    response = await fetch("/v1/asr/dysarthria/transcribe", { method: "POST", body: form, signal });
  } catch (error) {
    if (signal.aborted) throw error;
    throw new Error("暂时连接不到识别服务，可以稍后重试，或直接打字表达");
  }
  let value: unknown;
  try {
    value = await response.json();
  } catch {
    throw new Error("这次没有完成识别，可以换一段短录音，或直接打字表达");
  }
  const result = parseRecognition(value);
  if (!response.ok) throw new Error("识别服务暂时不可用，可以稍后重试或直接打字");
  return result;
}

export async function exampleRecording(signal: AbortSignal): Promise<Blob> {
  try {
    const response = await fetch("/demo/example.wav", { signal, cache: "no-store" });
    if (!response.ok) throw new Error("示例不可用");
    return await response.blob();
  } catch (error) {
    if (signal.aborted) throw error;
    throw new Error("本机示例暂时不可用，可以上传录音或直接打字体验");
  }
}
