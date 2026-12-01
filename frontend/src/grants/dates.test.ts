import assert from "node:assert/strict";
import { test } from "node:test";
import { editableDate, expiryFromDate } from "./dates.ts";

test("日期包含选择日并以家庭时区次日零点排他截止", () => {
  assert.equal(expiryFromDate("2026-12-02", "Asia/Shanghai"), "2026-12-02T16:00:00.000Z");
  assert.equal(editableDate("2026-12-02T16:00:00Z", "Asia/Shanghai"), "2026-12-02");
  assert.equal(editableDate("2026-12-02T16:00:00.000001Z", "Asia/Shanghai"), "2026-12-03");
});

test("转换使用所选日期的时区偏移，拒绝无效日期及无效时区", () => {
  assert.equal(expiryFromDate("2026-03-08", "America/New_York"), "2026-03-09T04:00:00.000Z");
  assert.equal(expiryFromDate("2026-11-01", "America/New_York"), "2026-11-02T05:00:00.000Z");
  assert.throws(() => expiryFromDate("2026-02-30", "Asia/Shanghai"));
  assert.throws(() => expiryFromDate("2026-12-02", "invalid/timezone"));
});
