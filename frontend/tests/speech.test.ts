import assert from "node:assert/strict";
import { test } from "node:test";
import { selectLocalVoice } from "../src/audio/speech.ts";

test("标准语音只选择设备本地中文音色", () => {
  const remote = { lang: "zh-CN", localService: false };
  const english = { lang: "en-US", localService: true };
  const chinese = { lang: "zh-CN", localService: true };
  assert.equal(selectLocalVoice([remote, english]), undefined);
  assert.equal(selectLocalVoice([remote, english, chinese]), chinese);
});
