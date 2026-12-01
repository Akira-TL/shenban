import assert from "node:assert/strict";
import { test } from "node:test";
import type { GrantConfiguration } from "../api/contracts.ts";
import { expiryForDraft, mergeRangeDraft } from "./forms.ts";

const original: GrantConfiguration = {
  scopes: ["report.read", "audio.read"],
  purposes: ["service"],
  consentId: "11111111-1111-4111-8111-111111111111",
  purposeConsents: [
    { purpose: "service", consentId: "11111111-1111-4111-8111-111111111111", policyVersion: "v1" },
  ],
  expiresAt: "2026-12-02T09:08:57.067841Z",
  orgId: "22222222-2222-4222-8222-222222222222",
};

test("未改日期保留精确截止，明确重新选择同一天才能变成当日截止", () => {
  assert.equal(expiryForDraft("2026-12-02", original, "Asia/Shanghai"), original.expiresAt);
  assert.equal(expiryForDraft("2026-12-03", original, "Asia/Shanghai"), "2026-12-03T16:00:00.000Z");
  assert.equal(
    expiryForDraft("2026-12-02", original, "Asia/Shanghai", true),
    "2026-12-02T16:00:00.000Z",
  );
});

test("冲突只保留实际修改的每一项，不恢复别人刚撤去的原音或覆盖新期限", () => {
  const draft = {
    scopes: ["report.read", "audio.read", "plan.read"],
    purposes: ["service"],
    expiresDate: "2026-12-02",
    confirmPlanWrite: false,
  } as const;
  const fresh: GrantConfiguration = {
    ...original,
    scopes: ["report.read"],
    expiresAt: "2026-12-03T04:00:00Z",
  };
  const merged = mergeRangeDraft(draft, original, fresh, "Asia/Shanghai");
  assert.deepEqual(new Set(merged.scopes), new Set(["report.read", "plan.read"]));
  assert.equal(merged.expiresDate, "2026-12-03");
  assert.equal(expiryForDraft(merged.expiresDate, fresh, "Asia/Shanghai"), fresh.expiresAt);
  assert.equal(
    mergeRangeDraft(draft, original, fresh, "Asia/Shanghai", true).expiresDate,
    "2026-12-02",
  );
});
