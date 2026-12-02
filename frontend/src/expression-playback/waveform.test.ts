import assert from "node:assert/strict";
import { test } from "node:test";
import { encodeWav } from "../audio/wav.ts";
import { waveform } from "./waveform.ts";

test("按实际采样窗口计算静音和非零幅值", () => {
  const source = new Float32Array(1280);
  source.fill(0.5, 640);
  const value = waveform(encodeWav(source));
  assert.equal(value.interval, 0.04);
  assert.equal(value.amplitudes[0], 0);
  assert.ok(Math.abs((value.amplitudes[1] ?? 0) - 0.5) < 0.00004);
});

test("截断的音频不生成波形", () => {
  const source = encodeWav(new Float32Array(1280));
  assert.throws(() => waveform(source.slice(0, -2)), /无法读取/);
});
