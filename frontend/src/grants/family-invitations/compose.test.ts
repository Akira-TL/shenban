import assert from "node:assert/strict";
import { test } from "node:test";
import { body, context } from "./fixtures.ts";
import { emptyDraft, invitationBody, invitationExpiry } from "./compose.ts";

test("邀请载荷保留用户核对的家庭截止时间及政策，只在确认后生成", () => {
  const draft = {
    ...emptyDraft(),
    name: " " + body.name,
    contact: body.inviteeContact.slice(15),
    duration: "maximum",
  };
  const now = Date.parse(context.meta.serverTime) + 4000;
  assert.throws(() => invitationBody(draft, context, now), /确认/);
  const submitted = invitationBody({ ...draft, confirmed: true }, context, now);
  assert.equal(submitted.inviteeContact, body.inviteeContact);
  assert.equal(submitted.name, body.name);
  assert.equal(Date.parse(submitted.expiresAt), Date.parse(body.expiresAt));
  assert.equal(submitted.policyDigest, context.data.policyDigest);
  assert.equal(submitted.childId, context.data.childId);
});

test("自选分钟不得越过政策期限，选择日期按家庭时区日末处理", () => {
  const draft = { ...emptyDraft(), duration: "custom", minutes: "61" };
  assert.throws(() => invitationExpiry(draft, context), /超出/);
  draft.minutes = "15";
  assert.equal(invitationExpiry(draft, context), "2026-12-01T08:15:00.000Z");
  const policy = {
    ...context,
    data: {
      ...context.data,
      validUntil: "2026-12-03T00:00:00Z",
      rules: [
        { role: "co_guardian" as const, actions: ["child.read"], maximumDurationSeconds: 86400 },
      ],
    },
  };
  assert.equal(
    invitationExpiry({ ...draft, duration: "date", date: "2026-12-01" }, policy),
    "2026-12-01T16:00:00.000Z",
  );
  assert.throws(
    () => invitationExpiry({ ...draft, duration: "date", date: "2026-12-02" }, policy),
    /超出/,
  );
});
