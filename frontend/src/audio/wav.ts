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
  view.setUint32(24, 16000, true);
  view.setUint32(28, 32000, true);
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
    const renderer = new OfflineAudioContext(
      1,
      Math.max(1, Math.ceil(audio.duration * 16000)),
      16000,
    );
    const source = renderer.createBufferSource();
    source.buffer = audio;
    source.connect(renderer.destination);
    source.start();
    const rendered = await renderer.startRendering();
    return new Blob([encodeWav(rendered.getChannelData(0))], { type: "audio/wav" });
  } catch (error) {
    if (error instanceof Error && error.message.includes("30秒")) throw error;
    throw new Error("这段录音暂时无法读取，可以换一段录音或直接打字");
  } finally {
    await context.close();
  }
}
