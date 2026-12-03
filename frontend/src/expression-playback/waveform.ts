import { readVoiceFailure } from "./api.ts";

const maxBytes = 16_000_000;

interface Envelope {
  readonly amplitudes: readonly number[];
  readonly interval: number;
}

export interface PlaybackWaveform extends Envelope {
  readonly blob: Blob;
}

function tag(view: DataView, offset: number): string {
  return String.fromCharCode(
    view.getUint8(offset),
    view.getUint8(offset + 1),
    view.getUint8(offset + 2),
    view.getUint8(offset + 3),
  );
}

export function waveform(bytes: ArrayBuffer): Envelope {
  const view = new DataView(bytes);
  if (
    bytes.byteLength < 44 ||
    tag(view, 0) !== "RIFF" ||
    tag(view, 8) !== "WAVE" ||
    view.getUint32(4, true) + 8 !== bytes.byteLength
  )
    throw new Error("无法读取播报音频。");
  let rate = 0;
  let data = 0;
  let frames = 0;
  for (let cursor = 12; cursor + 8 <= bytes.byteLength;) {
    const size = view.getUint32(cursor + 4, true);
    const offset = cursor + 8;
    if (offset + size > bytes.byteLength) throw new Error("播报音频不完整。");
    const name = tag(view, cursor);
    if (
      name === "fmt " &&
      size >= 16 &&
      view.getUint16(offset, true) === 1 &&
      view.getUint16(offset + 2, true) === 1 &&
      view.getUint16(offset + 14, true) === 16
    )
      rate = view.getUint32(offset + 4, true);
    if (name === "data" && size % 2 === 0) {
      data = offset;
      frames = size / 2;
    }
    cursor = offset + size + (size % 2);
  }
  if (!data || !frames || rate < 1000 || rate > 192_000) throw new Error("不支持此播报音频格式。");
  const bucket = Math.round(rate / 25);
  const amplitudes: number[] = [];
  for (let start = 0; start < frames; start += bucket) {
    const stop = Math.min(start + bucket, frames);
    let energy = 0;
    for (let frame = start; frame < stop; frame++) {
      const value = view.getInt16(data + frame * 2, true);
      energy += value * value;
    }
    amplitudes.push(Math.sqrt(energy / (stop - start)) / 32768);
  }
  return { amplitudes, interval: bucket / rate };
}

export async function readPlaybackWaveform(
  path: string,
  signal: AbortSignal,
): Promise<PlaybackWaveform> {
  if (!/^\/api\/v1\/playbacks\/[0-9a-f-]+\/audio$/.test(path))
    throw new Error("播报语音地址无效。");
  const current = AbortSignal.any([signal, AbortSignal.timeout(25_000)]);
  const response = await fetch(path, {
    headers: { Accept: "audio/wav" },
    credentials: "same-origin",
    mode: "same-origin",
    redirect: "error",
    cache: "no-store",
    signal: current,
  });
  if (!response.ok) await readVoiceFailure(response, current);
  if (
    !response.ok ||
    !response.headers.get("Content-Type")?.startsWith("audio/wav") ||
    Number(response.headers.get("Content-Length")) > maxBytes
  )
    throw new Error("播报语音暂不可用。");
  const bytes = await response.arrayBuffer();
  if (bytes.byteLength > maxBytes) throw new Error("播报音频超过限制。");
  return { ...waveform(bytes), blob: new Blob([bytes], { type: "audio/wav" }) };
}
