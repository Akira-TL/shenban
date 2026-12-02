import assert from "node:assert/strict";
import { test } from "node:test";
import { encodeWav } from "../src/audio/wav.ts";
import "../src/recording-upload/tests/capture.test.ts";

test("三个已知样本编码为16kHz单声道16位PCM WAV", () => {
  const buffer = encodeWav(new Float32Array([-1, 0, 1]));
  const view = new DataView(buffer);
  assert.equal(buffer.byteLength, 50);
  assert.equal(new TextDecoder().decode(buffer.slice(0, 4)), "RIFF");
  assert.equal(new TextDecoder().decode(buffer.slice(8, 12)), "WAVE");
  assert.equal(view.getUint16(22, true), 1);
  assert.equal(view.getUint32(24, true), 16000);
  assert.equal(view.getUint16(34, true), 16);
  assert.equal(view.getInt16(44, true), -32768);
  assert.equal(view.getInt16(46, true), 0);
  assert.equal(view.getInt16(48, true), 32767);
});
