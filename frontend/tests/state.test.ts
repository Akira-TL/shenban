import assert from "node:assert/strict";
import { test } from "node:test";
import { beginDraft, confirmDraft, revise } from "../src/state.ts";

test("识别候选只能先进入核对页面", () => {
  const state = beginDraft("我想喝水", "recognition");
  assert.equal(state.screen, "review");
  assert.equal(state.text, "我想喝水");
  assert.equal(state.source, "recognition");
});

test("只有明确确认才能得到展示文字", () => {
  const state = confirmDraft(beginDraft(" 我想喝水 ", "typed"));
  assert.equal(state.screen, "show");
  assert.equal(state.text, "我想喝水");
});

test("空白文字不能被确认为展示内容", () => {
  assert.throws(() => confirmDraft(beginDraft("   ", "typed")), /文字/);
});

test("修改已确认文字必须重新核对", () => {
  const state = revise(confirmDraft(beginDraft("我想喝水", "phrase")));
  assert.equal(state.screen, "review");
  assert.equal(state.source, "phrase");
});
