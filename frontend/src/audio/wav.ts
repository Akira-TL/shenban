export const RECORDING_RATE = 16000;
export const MAX_RECORDING_MS = 30000;

export function encodeWav(samples: Float32Array): ArrayBuffer {
  const buffer = new ArrayBuffer(44 + samples.length * 2);
  const view = new DataView(buffer);
  const write = (offset: number, text: string): void => {
    for (let index = 0; index < text.length; index += 1) {
      view.setUint8(offset + index, text.charCodeAt(index));
    }
  };
  write(0, "RIFF");
  view.setUint32(4, 36 + samples.length * 2, true);
  write(8, "WAVE");
  write(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, RECORDING_RATE, true);
  view.setUint32(28, RECORDING_RATE * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  write(36, "data");
  view.setUint32(40, samples.length * 2, true);
  samples.forEach((sample, index) => {
    const value = Math.min(32767, Math.max(-32768, Math.round(sample * 32768)));
    view.setInt16(44 + index * 2, value, true);
  });
  return buffer;
}

function renderer(length: number): OfflineAudioContext {
  return new OfflineAudioContext(1, Math.max(1, length), RECORDING_RATE);
}

async function renderWave(context: OfflineAudioContext, audio: AudioBuffer): Promise<Blob> {
  const source = context.createBufferSource();
  source.buffer = audio;
  source.connect(context.destination);
  source.start();
  const rendered = await context.startRendering();
  return new Blob([encodeWav(rendered.getChannelData(0))], { type: "audio/wav" });
}

export async function recordedWave(
  chunks: Float32Array[],
  frames: number,
  rate: number,
): Promise<Blob> {
  if (!frames) throw new Error("没有收到音频帧，请重新录音或改用打字。");
  const samples = new Float32Array(frames);
  let offset = 0;
  for (const part of chunks) {
    samples.set(part, offset);
    offset += part.length;
  }
  if (rate === RECORDING_RATE) return new Blob([encodeWav(samples)], { type: "audio/wav" });
  const output = renderer(Math.round((frames * RECORDING_RATE) / rate));
  const audio = output.createBuffer(1, frames, rate);
  audio.copyToChannel(samples, 0);
  return renderWave(output, audio);
}

export async function normalizeAudio(blob: Blob): Promise<Blob> {
  if (typeof AudioContext === "undefined" || typeof OfflineAudioContext === "undefined") {
    throw new Error("当前浏览器暂时不能处理录音，请换用支持音频的浏览器");
  }
  const context = new AudioContext();
  try {
    const audio = await context.decodeAudioData(await blob.arrayBuffer());
    if (audio.duration <= 0 || audio.duration > 30) {
      throw new Error("请选择一段30秒以内的有效录音，不会自动删去后面的内容");
    }
    return await renderWave(renderer(Math.ceil(audio.duration * RECORDING_RATE)), audio);
  } catch (error) {
    if (error instanceof Error && error.message.includes("30秒")) throw error;
    throw new Error("这段录音暂时无法读取，可以换一段录音或直接打字");
  } finally {
    await context.close();
  }
}
